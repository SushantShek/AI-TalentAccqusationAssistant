"""Resume parser (design doc section 7).

Extracts text from PDF (pypdf), DOCX (python-docx) or plain text, redacts emails, phone
numbers and street addresses before anything reaches a model, asks the LLM for structured
claims, and backs it with a heuristic extractor that still yields usable claims when the
model output is thin (the mock's generic structured output, for instance).
"""

from __future__ import annotations

import io
import re
from typing import Literal
from uuid import UUID

import structlog
from pydantic import BaseModel, Field

from interview_agent.config import Settings, get_settings
from interview_agent.core.models import ClaimKind, ResumeClaim, ResumeProfile
from interview_agent.prompts import PROMPT_VERSION, render
from interview_agent.providers.base import LLMMessage, LLMProvider, LLMRequest

log = structlog.get_logger(__name__)

MAX_CLAIMS = 20
MAX_RESUME_CHARS = 20_000


class ResumeParseError(ValueError):
    """The upload could not be read as a resume."""


# --------------------------------------------------------------------------------------
# Text extraction
# --------------------------------------------------------------------------------------


def extract_resume_text(data: bytes, filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "pdf" or data[:5] == b"%PDF-":
        return _extract_pdf(data)
    if ext == "docx" or data[:2] == b"PK":
        return _extract_docx(data)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1", errors="replace")


def _extract_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise ResumeParseError("pypdf is not installed") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:
        raise ResumeParseError(f"cannot read PDF: {type(exc).__name__}") from exc
    return "\n".join(pages)


def _extract_docx(data: bytes) -> str:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise ResumeParseError("python-docx is not installed") from exc
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise ResumeParseError(f"cannot read DOCX: {type(exc).__name__}") from exc
    lines = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            lines.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# Redaction
# --------------------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# At least nine digits with phone-style separators; year ranges like 2015-2019 have eight.
_PHONE_RE = re.compile(
    r"(?<![\w/])(?:\+?\d{1,3}[ \t.-]?)?(?:\(?\d{2,5}\)?[ \t.-]?)\d{2,5}[ \t.-]?\d{3,5}"
    r"(?:[ \t.-]?\d{2,4})?(?![\w/])"
)
_STREET_SUFFIX = (
    r"(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|boulevard|blvd|way|place|pl|court|ct|"
    r"terrace|square|sq|nagar|marg|layout|sector|block|colony|cross|main|apartments?|apt|"
    r"flat|suite|ste|floor|tower|phase)"
)
_ADDRESS_RE = re.compile(
    rf"\b\d{{1,5}}[A-Za-z]?(?:[-/]\d{{1,5}})?(?:,)?[ \t]+(?:[A-Za-z0-9.'-]+[ \t]+){{0,4}}"
    rf"{_STREET_SUFFIX}\b\.?(?:,?[ \t]*[A-Za-z .'-]+)?(?:,?[ \t]*\d{{5,6}})?",
    re.IGNORECASE,
)
_POSTCODE_RE = re.compile(r"\b(?:\d{5}(?:-\d{4})?|\d{6}|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b")
_LINKEDIN_RE = re.compile(
    r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", re.IGNORECASE
)


def redact_pii(text: str) -> str:
    """Remove emails, phone numbers, street addresses, postcodes and profile links."""
    text = _EMAIL_RE.sub("[email redacted]", text)
    text = _LINKEDIN_RE.sub("[profile link redacted]", text)

    def _phone(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return "[phone redacted]" if len(digits) >= 9 else m.group(0)

    text = _PHONE_RE.sub(_phone, text)
    text = _ADDRESS_RE.sub("[address redacted]", text)
    text = _POSTCODE_RE.sub("[postcode redacted]", text)
    return text


# --------------------------------------------------------------------------------------
# Heuristic extraction
# --------------------------------------------------------------------------------------

TECHNOLOGY_KEYWORDS: tuple[str, ...] = (
    "java",
    "kotlin",
    "scala",
    "python",
    "go",
    "golang",
    "rust",
    "c++",
    "c#",
    ".net",
    "node",
    "node.js",
    "typescript",
    "javascript",
    "react",
    "angular",
    "vue",
    "next.js",
    "spring",
    "spring boot",
    "django",
    "flask",
    "fastapi",
    "rails",
    "ruby",
    "php",
    "laravel",
    "swift",
    "objective-c",
    "android",
    "ios",
    "flutter",
    "graphql",
    "rest",
    "grpc",
    "kafka",
    "rabbitmq",
    "sqs",
    "sns",
    "kinesis",
    "pulsar",
    "redis",
    "memcached",
    "postgres",
    "postgresql",
    "mysql",
    "oracle",
    "sql server",
    "mongodb",
    "cassandra",
    "dynamodb",
    "elasticsearch",
    "opensearch",
    "neo4j",
    "snowflake",
    "bigquery",
    "redshift",
    "spark",
    "hadoop",
    "flink",
    "airflow",
    "dbt",
    "aws",
    "gcp",
    "azure",
    "ec2",
    "s3",
    "lambda",
    "ecs",
    "eks",
    "kubernetes",
    "k8s",
    "docker",
    "terraform",
    "ansible",
    "helm",
    "jenkins",
    "github actions",
    "gitlab ci",
    "argocd",
    "ci/cd",
    "prometheus",
    "grafana",
    "datadog",
    "new relic",
    "opentelemetry",
    "splunk",
    "linux",
    "nginx",
    "envoy",
    "istio",
    "microservices",
    "event sourcing",
    "cqrs",
    "ddd",
    "tdd",
    "junit",
    "pytest",
    "selenium",
    "cypress",
    "jvm",
    "gc",
    "garbage collection",
    "concurrency",
    "multithreading",
    "distributed systems",
    "system design",
    "caching",
    "sharding",
    "partitioning",
    "consistency",
    "idempotency",
    "sagas",
    "oauth",
    "oidc",
    "iam",
    "vpc",
    "networking",
    "machine learning",
    "pytorch",
    "tensorflow",
    "llm",
    "websockets",
    "webrtc",
    "livekit",
    "mlops",
    "data pipelines",
    "etl",
    "soa",
    "sre",
    "slo",
    "incident management",
)

_TECH_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (kw, re.compile(rf"(?<![\w+#.]){re.escape(kw)}(?![\w+#])", re.IGNORECASE))
    for kw in sorted(TECHNOLOGY_KEYWORDS, key=len, reverse=True)
]

_YEARS_EXPERIENCE_RE = re.compile(
    r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+\w+){0,3}?\s+experience",
    re.IGNORECASE,
)
_YEARS_INLINE_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\b", re.IGNORECASE)
_DATE_RANGE_RE = re.compile(
    r"\b((?:19|20)\d{2})\s*(?:-|\u2013|\u2014|to|until)\s*((?:19|20)\d{2}|present|current|now|date|today)\b",
    re.IGNORECASE,
)
_SKILLS_HEADER_RE = re.compile(
    r"^\s*(?:technical\s+)?(?:skills?|technologies|tech(?:nical)?\s+stack|tools|languages|frameworks|"
    r"core\s+competencies|expertise)\s*[:\-\u2013]\s*(.+)$",
    re.IGNORECASE,
)
_ACTION_VERBS = (
    "built",
    "designed",
    "led",
    "lead",
    "migrated",
    "reduced",
    "improved",
    "implemented",
    "owned",
    "scaled",
    "delivered",
    "architected",
    "introduced",
    "launched",
    "developed",
    "re-architected",
    "rewrote",
    "automated",
    "cut",
    "increased",
    "decreased",
    "mentored",
    "drove",
    "shipped",
    "optimised",
    "optimized",
    "established",
    "defined",
    "ran",
)
_ACTION_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(v) for v in _ACTION_VERBS) + r")\b", re.IGNORECASE
)
_NUMBER_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|\b(?:percent|x|ms|k|m|million|billion|users|rps|qps|tps)\b)|\$\d",
    re.IGNORECASE,
)
_ROLE_RE = re.compile(
    r"\b((?:senior|sr\.?|lead|principal|staff|chief|head\s+of|vp|director)?\s*"
    r"(?:software|backend|back-end|frontend|front-end|full[- ]stack|platform|data|cloud|devops|"
    r"site\s+reliability|machine\s+learning|ml|solutions?|enterprise|technical|engineering)?\s*"
    r"(?:engineer|developer|architect|lead|manager|programmer|consultant))\b"
    r"(?:\s*(?:at|@|,|-|\u2013|\|)\s*([A-Z][\w&.' -]{1,40}))?",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*\u2022\u2013\u2023\u25aa\u25cfo]|\d+[.)])\s+")


def technologies_in(text: str) -> list[str]:
    found: list[str] = []
    lower = text.lower()
    for kw, pattern in _TECH_PATTERNS:
        if kw in lower and pattern.search(text):
            canonical = {
                "k8s": "kubernetes",
                "golang": "go",
                "postgres": "postgresql",
                "node": "node.js",
            }.get(kw, kw)
            if canonical not in found:
                found.append(canonical)
    return found[:8]


def heuristic_stated_years(text: str) -> float | None:
    explicit = [float(m.group(1)) for m in _YEARS_EXPERIENCE_RE.finditer(text)]
    explicit = [y for y in explicit if 0 < y < 50]
    if explicit:
        return max(explicit)
    spans: list[tuple[int, int]] = []
    for m in _DATE_RANGE_RE.finditer(text):
        start = int(m.group(1))
        end_text = m.group(2).lower()
        end = 2026 if not end_text.isdigit() else int(end_text)
        if 1970 <= start <= end <= 2100:
            spans.append((start, end))
    if not spans:
        return None
    spans.sort()
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    total = sum(end - start for start, end in merged)
    return float(total) if 0 < total < 50 else None


def _dedupe(claims: list[ResumeClaim]) -> list[ResumeClaim]:
    seen: set[str] = set()
    out: list[ResumeClaim] = []
    for claim in claims:
        key = re.sub(r"\W+", " ", claim.text.lower()).strip()
        if key and key not in seen:
            seen.add(key)
            out.append(claim)
    return out


def heuristic_claims(text: str) -> list[ResumeClaim]:
    """Skills lines, bullet achievements and projects, roles with years, from redacted text."""
    claims: list[ResumeClaim] = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for line in lines:
        header = _SKILLS_HEADER_RE.match(line)
        if header:
            for raw in re.split(r"[,;|/\u2022]", header.group(1)):
                skill = raw.strip().strip(".")
                if not skill or len(skill) > 40:
                    continue
                years_m = _YEARS_INLINE_RE.search(skill)
                years = float(years_m.group(1)) if years_m else None
                skill_name = _YEARS_INLINE_RE.sub("", skill).strip(" ()-")
                if len(skill_name) < 2:
                    continue
                claims.append(
                    ResumeClaim(
                        kind="skill",
                        text=skill_name,
                        evidence=line[:300],
                        years=years,
                        technologies=technologies_in(skill_name) or [skill_name.lower()],
                    )
                )
            continue
        role = _ROLE_RE.search(line)
        if role and len(line) < 120 and not _BULLET_RE.match(line):
            range_m = _DATE_RANGE_RE.search(line)
            years = None
            if range_m:
                end_text = range_m.group(2).lower()
                end = 2026 if not end_text.isdigit() else int(end_text)
                years = float(max(0, end - int(range_m.group(1))))
            claims.append(
                ResumeClaim(
                    kind="role",
                    text=" ".join(role.group(1).split()),
                    evidence=line[:300],
                    years=years,
                    technologies=technologies_in(line),
                )
            )
            continue
        is_bullet = bool(_BULLET_RE.match(line))
        body = _BULLET_RE.sub("", line)
        techs = technologies_in(body)
        if (
            (is_bullet or _ACTION_RE.search(body))
            and (techs or _NUMBER_RE.search(body))
            and len(body) > 20
        ):
            kind: ClaimKind = "achievement" if _NUMBER_RE.search(body) else "project"
            years_m = _YEARS_INLINE_RE.search(body)
            claims.append(
                ResumeClaim(
                    kind=kind,
                    text=_short(body, 110),
                    evidence=body[:300],
                    years=float(years_m.group(1)) if years_m else None,
                    technologies=techs,
                )
            )
    if not any(c.kind == "skill" for c in claims):
        # No skills section: promote frequently mentioned technologies to skill claims.
        counts: dict[str, int] = {}
        for line in lines:
            for tech in technologies_in(line):
                counts[tech] = counts.get(tech, 0) + 1
        for tech, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:8]:
            evidence = next((ln for ln in lines if tech in ln.lower()), tech)
            claims.append(
                ResumeClaim(kind="skill", text=tech, evidence=evidence[:300], technologies=[tech])
            )
    return _dedupe(claims)[:MAX_CLAIMS]


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text.rstrip(".")
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "..."


# --------------------------------------------------------------------------------------
# LLM extraction and merge
# --------------------------------------------------------------------------------------


class ClaimOutput(BaseModel):
    kind: Literal["skill", "project", "role", "achievement"] = "skill"
    text: str = ""
    evidence: str = ""
    years: float | None = None
    technologies: list[str] = Field(default_factory=list)


class ResumeExtraction(BaseModel):
    stated_years: float | None = None
    summary: str = ""
    claims: list[ClaimOutput] = Field(default_factory=list)


def _usable(text: str) -> bool:
    t = text.strip()
    return len(t) >= 3 and not t.lower().startswith("mock ")


async def parse_resume(
    data: bytes,
    filename: str,
    *,
    candidate_id: UUID,
    llm: LLMProvider,
    settings: Settings | None = None,
) -> ResumeProfile:
    """Extract, redact, ask the model for claims, and merge with the heuristic extractor."""
    settings = settings or get_settings()
    raw = extract_resume_text(data, filename)
    if not raw.strip():
        raise ResumeParseError("no text could be extracted from the resume")
    text = redact_pii(raw)[:MAX_RESUME_CHARS]

    heuristic = heuristic_claims(text)
    heuristic_years = heuristic_stated_years(text)

    extraction = ResumeExtraction()
    try:
        request = LLMRequest(
            model=settings.llm_conversation_model,
            system=render("resume_parsing", resume_text=text),
            messages=[LLMMessage(role="user", content="Extract the claims from the resume above.")],
            max_tokens=4096,
            temperature=0.0,
            cache_system=False,
            metadata={"purpose": "resume_parsing", "prompt_version": PROMPT_VERSION},
        )
        extraction = await llm.structured(request, ResumeExtraction)
    except Exception as exc:
        log.warning("resume.llm_extraction_failed", error=type(exc).__name__)

    llm_claims = [
        ResumeClaim(
            kind=c.kind,
            text=_short(c.text, 110),
            evidence=(c.evidence or c.text)[:300],
            years=c.years if c.years is not None and 0 < c.years < 50 else None,
            technologies=[t.strip() for t in c.technologies if _usable(t)][:8],
        )
        for c in extraction.claims
        if _usable(c.text)
    ]
    thin = len(llm_claims) < 3
    claims = _dedupe([*llm_claims, *heuristic])[:MAX_CLAIMS]
    llm_years = extraction.stated_years
    plausible = llm_years is not None and 1 <= llm_years < 50
    # A thin model output is not trusted for years either; the heuristic reads the dates.
    years = llm_years if plausible and (not thin or heuristic_years is None) else heuristic_years
    summary = extraction.summary.strip() if _usable(extraction.summary) else ""
    if not summary:
        kinds = {
            k: sum(1 for c in claims if c.kind == k)
            for k in ("skill", "project", "role", "achievement")
        }
        summary = (
            f"{kinds['skill']} skills, {kinds['project']} projects, {kinds['role']} roles and "
            f"{kinds['achievement']} achievements extracted"
            + (f"; about {years:g} years stated." if years else ".")
        )
    log.info(
        "resume.parsed",
        candidate_id=str(candidate_id),
        claims=len(claims),
        llm_claims=len(llm_claims),
        heuristic_claims=len(heuristic),
        thin=thin,
    )
    return ResumeProfile(
        candidate_id=candidate_id, stated_years=years, claims=claims, summary=summary
    )
