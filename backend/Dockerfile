# syntax=docker/dockerfile:1.7
# -----------------------------------------------------------------------------
# Interview Agent backend image: FastAPI API, Celery worker and LiveKit agent all
# run from this one image; the process is chosen by the container command.
#
#   docker build -t interview-agent/backend .                         # api / worker
#   docker build -t interview-agent/agent --build-arg UV_EXTRAS=voice . # agent (+voice)
#   docker build --build-arg UV_EXTRAS="voice vision" .                # agent + mediapipe
#
# Stages: uv (binary only) -> builder (uv sync into /app/.venv) -> runtime (python slim,
# non-root). Dependencies are installed in a layer of their own from pyproject + uv.lock,
# so editing application code does not reinstall them.
# -----------------------------------------------------------------------------
ARG PYTHON_VERSION=3.13
ARG UV_VERSION=0.11.32
# Override to a registry mirror in air-gapped builds, e.g. --build-arg UV_IMAGE=mirror.local/astral-sh/uv
ARG UV_IMAGE=ghcr.io/astral-sh/uv

# uv is copied from the official image rather than pip-installed: pinned, tiny, no Python
# needed to run it.
# Empty by default; compose / --build-context corpca=infra/certs replaces it (infra/certs/README.md).
FROM scratch AS corpca

FROM ${UV_IMAGE}:${UV_VERSION} AS uv

# ---- builder ----------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim-bookworm AS builder

# Space-separated list of optional-dependency groups from pyproject.toml
# ("voice", "vision", "local-speech"). Empty for the API and Celery worker.
ARG UV_EXTRAS=""

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=uv /uv /uvx /usr/local/bin/

# Build tools only for sdists without a wheel for this platform (rare on 3.13 but
# cheap insurance); they stay in the builder stage.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1) Dependencies only (cached until pyproject.toml / uv.lock change).
#    README.md is required by hatchling (pyproject `readme = "README.md"`).
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    set -eu; \
    EXTRA_ARGS=""; for e in ${UV_EXTRAS}; do EXTRA_ARGS="${EXTRA_ARGS} --extra ${e}"; done; \
    uv sync --frozen --no-dev --no-install-project ${EXTRA_ARGS}

# 2) Application code (interview_agent/, alembic/, alembic.ini, scripts/ -- everything
#    else is excluded by .dockerignore), installed non-editable into the venv.
COPY . ./
RUN --mount=type=cache,target=/root/.cache/uv \
    set -eu; \
    EXTRA_ARGS=""; for e in ${UV_EXTRAS}; do EXTRA_ARGS="${EXTRA_ARGS} --extra ${e}"; done; \
    uv sync --frozen --no-dev --no-editable ${EXTRA_ARGS}

# ---- runtime ----------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

ARG UV_EXTRAS=""
LABEL org.opencontainers.image.title="interview-agent-backend" \
      org.opencontainers.image.source="https://github.com/your-org/interview-agent" \
      io.interview-agent.uv-extras="${UV_EXTRAS}"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}" \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    APP_ENV=prod

# curl: compose/k8s health probes. tini: correct signal forwarding so SIGTERM reaches
# uvicorn / celery / the agent (which must drain its rooms before exiting).
# libgomp1: numpy / onnx runtime (voice + face-match extras) at runtime.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl tini libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --home-dir /app --no-create-home --shell /usr/sbin/nologin app

# Optional corporate root CA (named build context `corpca`, see infra/certs/README.md): appended
# to the system bundle, which Python's ssl/httpx use via SSL_CERT_FILE, so the container can reach
# HTTPS APIs through a TLS-inspecting proxy. No certificate there means no change.
COPY --from=corpca / /tmp/corp-certs/
RUN set -eu; for f in /tmp/corp-certs/*.crt; do [ -f "$f" ] || continue; cat "$f" >> /etc/ssl/certs/ca-certificates.crt; done; rm -rf /tmp/corp-certs
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt     REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

WORKDIR /app
COPY --from=builder --chown=app:app /app /app

USER app

# Default: the API. docker-compose.yml / the Helm chart override the command for the
# worker (`celery -A interview_agent.workers.celery_app worker`), the agent
# (`python -m interview_agent.agent.main start`) and migrations (`alembic upgrade head`).
EXPOSE 8000
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "interview_agent.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
