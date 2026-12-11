"""FastAPI application factory.

Three API groups share one service: the console API (``/api/v1``), the candidate API
(``/candidate/v1``) and the agent/worker API (``/agent/v1``).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from interview_agent.api.auth import AuthError, OIDCValidator
from interview_agent.api.authz import build_authorizer
from interview_agent.api.errors import ConflictError, ForbiddenError, NotFoundError
from interview_agent.api.live import LiveBus
from interview_agent.api.routers import (
    agent,
    audit,
    candidate,
    candidates,
    copilot,
    idv,
    interviews,
    me,
    reports,
    requisitions,
    topic_sheets,
)
from interview_agent.config import Settings, get_settings
from interview_agent.core.state import InvalidTransition
from interview_agent.db.audit import AuditLog
from interview_agent.db.session import get_sessionmaker
from interview_agent.providers.registry import (
    build_llm,
    build_object_store,
    build_workflow_runner,
    default_llm,
    default_object_store,
)

log = structlog.get_logger("interview_agent.api")


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, level.upper(), logging.INFO)
        ),
        cache_logger_on_first_use=False,
    )


def _configure_otel(app: FastAPI, settings: Settings) -> None:
    if not settings.otel_exporter_otlp_endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider

        provider = TracerProvider(resource=Resource.create({"service.name": "interview-agent-api"}))
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint))
            )
        except ImportError:
            log.warning("otel exporter not installed; tracing stays in-process")
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    except Exception as exc:  # instrumentation is never fatal
        log.warning("otel setup skipped", error=type(exc).__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    # Register worker tasks with the in-process registry (the Celery runner submits by name).
    import interview_agent.workers.tasks  # noqa: F401

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        live: LiveBus = app.state.live
        await live.aclose()
        authorizer = app.state.authorizer
        if hasattr(authorizer, "aclose"):
            await authorizer.aclose()

    app = FastAPI(
        title="Interview Agent API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "prod" else None,
    )
    app.state.settings = settings
    app.state.sessionmaker = get_sessionmaker(settings)
    app.state.audit = AuditLog(app.state.sessionmaker)
    app.state.authorizer = build_authorizer(
        cerbos_url=settings.cerbos_url, app_env=settings.app_env
    )
    app.state.oidc = OIDCValidator(settings)
    # Share the process-wide store/LLM singletons with the worker tasks when running on the
    # default settings (the in-process runner executes tasks inside the API process).
    default = settings is get_settings()
    app.state.object_store = default_object_store() if default else build_object_store(settings)
    app.state.workflow_runner = build_workflow_runner(settings)
    app.state.live = LiveBus(settings.redis_url)
    app.state.llm = default_llm() if default else build_llm(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.console_app_url, settings.candidate_app_url],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def request_logging(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception(
                "request failed",
                method=request.method,
                path=request.url.path,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            raise
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        # Route templates only: no query strings, bodies or identifiers that could carry PII.
        log.info(
            "request",
            method=request.method,
            route=getattr(route, "path", request.url.path),
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response

    _register_error_handlers(app)
    _register_routes(app)
    _configure_otel(app, settings)
    return app


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(
            status_code=401, content={"detail": exc.detail}, headers={"WWW-Authenticate": "Bearer"}
        )

    @app.exception_handler(ForbiddenError)
    async def _forbidden(_: Request, exc: ForbiddenError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": exc.detail})

    @app.exception_handler(NotFoundError)
    async def _not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": exc.detail})

    @app.exception_handler(ConflictError)
    async def _conflict(_: Request, exc: ConflictError) -> JSONResponse:
        content: dict[str, object] = {"detail": exc.detail}
        if exc.blockers:
            content["blockers"] = exc.blockers
        return JSONResponse(status_code=409, content=content)

    @app.exception_handler(InvalidTransition)
    async def _invalid_transition(_: Request, exc: InvalidTransition) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc), "current": exc.current.value, "target": exc.target.value},
        )


def _register_routes(app: FastAPI) -> None:
    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    async def readyz(request: Request) -> JSONResponse:
        checks: dict[str, str] = {}
        try:
            async with request.app.state.sessionmaker() as session:
                await session.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:
            checks["database"] = f"error: {type(exc).__name__}"
        checks["redis"] = "ok" if await request.app.state.live.ping() else "unavailable"
        ready = checks["database"] == "ok"
        return JSONResponse(
            status_code=200 if ready else 503, content={"ready": ready, "checks": checks}
        )

    for router in (
        requisitions.router,
        topic_sheets.router,
        candidates.router,
        interviews.router,
        copilot.router,
        idv.router,
        reports.router,
        audit.router,
        me.router,
    ):
        app.include_router(router, prefix="/api/v1")
    app.include_router(candidate.router, prefix="/candidate/v1")
    app.include_router(agent.router, prefix="/agent/v1")


app = create_app()
