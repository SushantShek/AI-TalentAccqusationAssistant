"""Topic sheet parser (design doc section 7).

Accepts CSV, JSON (a list of topic objects, or ``{"topics": [...]}``) and DOCX (the first
table, with the same headers as the CSV) and returns the same :class:`Topic` list.

Expected columns: ``topic``, ``subtopics`` (``;``-separated), ``weight`` (1-5),
``must_cover`` (true/false), ``target_depth`` (1-4), ``band_notes``.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from interview_agent.core.models import Topic


class TopicSheetParseError(ValueError):
    """The upload could not be turned into topics."""


_HEADER_ALIASES: dict[str, str] = {
    "topic": "name",
    "topics": "name",
    "name": "name",
    "title": "name",
    "subtopic": "subtopics",
    "subtopics": "subtopics",
    "sub_topics": "subtopics",
    "weight": "weight",
    "priority": "weight",
    "must_cover": "must_cover",
    "mustcover": "must_cover",
    "required": "must_cover",
    "target_depth": "target_depth",
    "targetdepth": "target_depth",
    "depth": "target_depth",
    "band_notes": "band_notes",
    "bandnotes": "band_notes",
    "notes": "band_notes",
}

_TRUE = {"true", "yes", "y", "1", "t", "x", "required", "must"}
_FALSE = {"false", "no", "n", "0", "f", "", "optional", "none"}


def _norm_header(header: str) -> str:
    key = header.strip().lower().replace(" ", "_").replace("-", "_").lstrip("﻿")
    return _HEADER_ALIASES.get(key, key)


def _parse_bool(value: Any, *, row: int) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise TopicSheetParseError(f"row {row}: cannot read must_cover value {value!r}")


def _parse_int(value: Any, *, default: int, lo: int, hi: int, field: str, row: int) -> int:
    if value is None or str(value).strip() == "":
        return default
    try:
        number = int(float(str(value).strip()))
    except ValueError as exc:
        raise TopicSheetParseError(f"row {row}: {field} must be a number, got {value!r}") from exc
    return max(lo, min(hi, number))


def _parse_subtopics(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value).strip()
    if not text:
        return []
    sep = ";" if ";" in text else "|" if "|" in text else ","
    return [part.strip() for part in text.split(sep) if part.strip()]


def topic_from_row(row: Mapping[str, Any], *, row_number: int) -> Topic | None:
    data = {_norm_header(str(k)): v for k, v in row.items() if k is not None}
    name = str(data.get("name") or "").strip()
    if not name:
        if any(str(v or "").strip() for v in data.values()):
            raise TopicSheetParseError(f"row {row_number}: missing topic name")
        return None
    notes = data.get("band_notes")
    notes_text = str(notes).strip() if notes is not None else ""
    try:
        return Topic(
            name=name,
            subtopics=_parse_subtopics(data.get("subtopics")),
            weight=_parse_int(
                data.get("weight"), default=3, lo=1, hi=5, field="weight", row=row_number
            ),
            must_cover=_parse_bool(data.get("must_cover", False), row=row_number),
            target_depth=_parse_int(
                data.get("target_depth"),
                default=3,
                lo=1,
                hi=4,
                field="target_depth",
                row=row_number,
            ),
            band_notes=notes_text or None,
        )
    except ValidationError as exc:
        raise TopicSheetParseError(f"row {row_number}: {exc.errors()[0]['msg']}") from exc


def _detect_format(data: bytes, filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("csv", "json", "docx"):
        return ext
    if data[:2] == b"PK":
        return "docx"
    head = data.lstrip()[:1]
    if head in (b"[", b"{"):
        return "json"
    return "csv"


def _parse_csv(data: bytes) -> list[Topic]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise TopicSheetParseError("CSV has no header row")
    topics: list[Topic] = []
    for i, row in enumerate(reader, start=2):
        topic = topic_from_row(row, row_number=i)
        if topic is not None:
            topics.append(topic)
    return topics


def _parse_json(data: bytes) -> list[Topic]:
    try:
        payload = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TopicSheetParseError(f"invalid JSON: {exc}") from exc
    if isinstance(payload, dict):
        payload = payload.get("topics", payload.get("items"))
    if not isinstance(payload, list):
        raise TopicSheetParseError('JSON must be a list of topic objects or {"topics": [...]}')
    topics: list[Topic] = []
    for i, row in enumerate(payload, start=1):
        if not isinstance(row, dict):
            raise TopicSheetParseError(f"item {i}: expected an object")
        topic = topic_from_row(row, row_number=i)
        if topic is not None:
            topics.append(topic)
    return topics


def _parse_docx(data: bytes) -> list[Topic]:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise TopicSheetParseError("python-docx is not installed") from exc
    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        raise TopicSheetParseError(f"cannot open DOCX: {type(exc).__name__}") from exc
    if not document.tables:
        raise TopicSheetParseError("DOCX contains no table")
    table = document.tables[0]
    rows = [[cell.text for cell in row.cells] for row in table.rows]
    if len(rows) < 2:
        raise TopicSheetParseError("DOCX table has no data rows")
    headers = rows[0]
    topics: list[Topic] = []
    for i, cells in enumerate(rows[1:], start=2):
        row = dict(zip(headers, cells, strict=False))
        topic = topic_from_row(row, row_number=i)
        if topic is not None:
            topics.append(topic)
    return topics


def parse_topic_sheet(data: bytes, filename: str) -> list[Topic]:
    """Parse a CSV, JSON or DOCX upload into topics; raises :class:`TopicSheetParseError`."""
    if not data or not data.strip():
        raise TopicSheetParseError("empty upload")
    fmt = _detect_format(data, filename)
    if fmt == "csv":
        topics = _parse_csv(data)
    elif fmt == "json":
        topics = _parse_json(data)
    else:
        topics = _parse_docx(data)
    if not topics:
        raise TopicSheetParseError("no topics found")
    return topics
