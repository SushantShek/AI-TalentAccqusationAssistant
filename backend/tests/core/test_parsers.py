"""Topic sheet and resume parsers."""

from __future__ import annotations

import io
import json
from uuid import uuid4

import pytest
from docx import Document

from interview_agent.core.parsers import (
    ResumeParseError,
    TopicSheetParseError,
    extract_resume_text,
    heuristic_claims,
    heuristic_stated_years,
    parse_resume,
    parse_topic_sheet,
    redact_pii,
)
from interview_agent.providers.llm.mock import MockLLM
from tests.core.conftest import SHEET_CSV

RESUME_LINES = [
    "Asha Verma",
    "Senior Software Engineer | asha.verma@example.com | +91 98765 43210",
    "12 Lakeview Road, Bengaluru 560001",
    "Summary: 9 years of experience building payment systems on the JVM.",
    "Skills: Java (9 years), Spring Boot, Kafka, PostgreSQL, Redis, Kubernetes, Terraform",
    "Experience",
    "Tech Lead at Finbank, 2019 - Present",
    "- Led the migration of the billing service to Kafka with idempotent consumers.",
    "- Cut p99 latency by 40% by introducing Redis caching in front of PostgreSQL.",
    "Software Engineer at ShopCo, 2015 - 2019",
    "- Built CI/CD pipelines with Terraform and GitHub Actions for 30 services.",
]


def minimal_pdf(lines: list[str]) -> bytes:
    """A hand-written single-page PDF with a text content stream pypdf can read."""
    body = " T* ".join(f"({ln.replace('(', '').replace(')', '')}) Tj" for ln in lines)
    stream = f"BT /F1 11 Tf 14 TL 72 740 Td {body} ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def resume_docx(lines: list[str]) -> bytes:
    doc = Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---- topic sheets --------------------------------------------------------------------


def test_parse_csv_sheet() -> None:
    topics = parse_topic_sheet(SHEET_CSV, "sheet.csv")
    assert [t.name for t in topics][:2] == ["Distributed systems", "Java and JVM"]
    ds = topics[0]
    assert ds.subtopics == ["consistency", "partitioning", "idempotency"]
    assert ds.weight == 5 and ds.must_cover is True and ds.target_depth == 4
    assert ds.band_notes == "TL+: incident stories"
    cloud = topics[2]
    assert cloud.must_cover is False and cloud.band_notes is None


def test_parse_json_sheet_list_and_wrapped() -> None:
    rows = [
        {
            "topic": "Kafka",
            "subtopics": ["partitions", "consumer groups"],
            "weight": 4,
            "must_cover": "yes",
            "target_depth": 3,
        },
        {
            "name": "Observability",
            "subtopics": "metrics;tracing",
            "weight": "2",
            "must_cover": False,
        },
    ]
    topics = parse_topic_sheet(json.dumps(rows).encode(), "sheet.json")
    assert [t.name for t in topics] == ["Kafka", "Observability"]
    assert topics[0].must_cover is True and topics[0].subtopics == ["partitions", "consumer groups"]
    assert topics[1].target_depth == 3 and topics[1].subtopics == ["metrics", "tracing"]
    wrapped = parse_topic_sheet(json.dumps({"topics": rows}).encode(), "upload.bin")
    assert len(wrapped) == 2


def test_parse_docx_sheet_first_table() -> None:
    doc = Document()
    doc.add_paragraph("Topic sheet for Tech Lead")
    table = doc.add_table(rows=1, cols=6)
    for cell, header in zip(
        table.rows[0].cells,
        ["Topic", "Subtopics", "Weight", "Must Cover", "Target Depth", "Band Notes"],
        strict=True,
    ):
        cell.text = header
    for values in (
        ["System design", "capacity; caching; queues", "5", "true", "4", "Architect: multi-region"],
        ["Testing strategy", "unit; contract", "2", "no", "2", ""],
    ):
        row = table.add_row()
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    buf = io.BytesIO()
    doc.save(buf)
    topics = parse_topic_sheet(buf.getvalue(), "sheet.docx")
    assert [t.name for t in topics] == ["System design", "Testing strategy"]
    assert topics[0].subtopics == ["capacity", "caching", "queues"]
    assert topics[0].weight == 5 and topics[0].must_cover and topics[0].target_depth == 4
    assert topics[1].must_cover is False and topics[1].band_notes is None


def test_sheet_errors() -> None:
    with pytest.raises(TopicSheetParseError):
        parse_topic_sheet(b"", "sheet.csv")
    with pytest.raises(TopicSheetParseError, match="row 2"):
        parse_topic_sheet(b"topic,weight\n,5\n", "sheet.csv")
    with pytest.raises(TopicSheetParseError, match="must_cover"):
        parse_topic_sheet(b"topic,must_cover\nKafka,sometimes\n", "sheet.csv")
    with pytest.raises(TopicSheetParseError):
        parse_topic_sheet(b"{not json", "sheet.json")


# ---- resumes -------------------------------------------------------------------------


def test_redaction_removes_contact_details_but_keeps_years() -> None:
    text = "\n".join(RESUME_LINES)
    redacted = redact_pii(text)
    assert "asha.verma@example.com" not in redacted
    assert "98765" not in redacted
    assert "Lakeview Road" not in redacted
    assert "560001" not in redacted
    assert "2015 - 2019" in redacted
    assert "9 years of experience" in redacted
    assert "[email redacted]" in redacted and "[phone redacted]" in redacted


def test_heuristic_claims_and_years() -> None:
    text = redact_pii("\n".join(RESUME_LINES))
    claims = heuristic_claims(text)
    kinds = {c.kind for c in claims}
    assert {"skill", "achievement", "project", "role"} <= kinds
    java = next(c for c in claims if c.text.lower() == "java")
    assert java.years == 9 and "java" in java.technologies
    achievement = next(c for c in claims if c.kind == "achievement")
    assert "40%" in achievement.evidence and "redis" in achievement.technologies
    roles = [c for c in claims if c.kind == "role"]
    assert any(c.years is not None and c.years >= 4 for c in roles), "date ranges give role years"
    assert heuristic_stated_years(text) == 9.0
    assert heuristic_stated_years("Engineer, 2015 - 2019\nLead, 2019 - Present") == 11.0


async def test_parse_resume_docx_with_mock_llm(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    profile = await parse_resume(
        resume_docx(RESUME_LINES), "resume.docx", candidate_id=uuid4(), llm=llm, settings=settings
    )
    assert profile.stated_years == 9.0
    assert len(profile.claims) >= 5
    techs = {t for c in profile.claims for t in c.technologies}
    assert {"java", "kafka"} <= techs
    assert all("example.com" not in c.evidence for c in profile.claims)
    assert "example.com" not in profile.summary
    assert profile.summary
    sent = llm.requests[-1].system
    assert "asha.verma@example.com" not in sent and "98765" not in sent, (
        "PII never reaches the model"
    )


async def test_parse_resume_minimal_pdf(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    pdf = minimal_pdf(RESUME_LINES)
    text = extract_resume_text(pdf, "resume.pdf")
    assert "Kafka" in text and "9 years" in text
    profile = await parse_resume(
        pdf, "resume.pdf", candidate_id=uuid4(), llm=llm, settings=settings
    )
    assert profile.claims
    assert any(c.kind == "skill" for c in profile.claims)


async def test_parse_resume_uses_llm_claims_when_rich(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    from interview_agent.core.parsers.resume import ClaimOutput, ResumeExtraction

    llm.script_structured(
        ResumeExtraction(
            stated_years=8,
            summary="Backend engineer focused on payments.",
            claims=[
                ClaimOutput(
                    kind="project",
                    text="Billing on Kafka",
                    evidence="Led the migration of the billing service to Kafka.",
                    technologies=["kafka"],
                ),
                ClaimOutput(
                    kind="skill",
                    text="Java",
                    evidence="Java (9 years)",
                    years=9,
                    technologies=["java"],
                ),
                ClaimOutput(
                    kind="achievement",
                    text="p99 down 40%",
                    evidence="Cut p99 latency by 40%.",
                    technologies=["redis"],
                ),
            ],
        )
    )
    profile = await parse_resume(
        "\n".join(RESUME_LINES).encode(),
        "resume.txt",
        candidate_id=uuid4(),
        llm=llm,
        settings=settings,
    )
    assert profile.stated_years == 8
    assert profile.summary == "Backend engineer focused on payments."
    assert [c.text for c in profile.claims[:3]] == ["Billing on Kafka", "Java", "p99 down 40%"]


async def test_parse_resume_rejects_empty(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ResumeParseError):
        await parse_resume(b"   ", "resume.txt", candidate_id=uuid4(), llm=llm, settings=settings)
