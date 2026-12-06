"""Capability Atlas evidence contract and safe normalization helpers."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator


SCHEMA_VERSION = "1.0"
EXTRACTION_VERSION = "step2-pydantic-v1"
EvidenceStatus = Literal[
    "unreviewed",
    "author_reported",
    "supporting_artifacts_available",
    "independently_reproduced",
]


class EvidenceRecord(BaseModel):
    """One source-attributed evidence item; unknown facts are represented by null."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    source: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    source_url: AnyHttpUrl
    published_at: datetime | None = None
    collected_at: datetime
    project_url: AnyHttpUrl | None = None
    domain: str = Field(min_length=1)
    company: str | None = None
    model_version: str | None = None
    reported_outcome: str | None = None
    human_assistance: str | None = "unknown"
    evidence_excerpt: str | None = None
    evidence_status: EvidenceStatus = "unreviewed"
    limitations: str = Field(min_length=1)
    extraction_version: str = EXTRACTION_VERSION

    @field_validator("source", "source_id", "title", "domain", "limitations", mode="before")
    @classmethod
    def strip_required_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("source_url", "project_url", mode="before")
    @classmethod
    def normalize_url(cls, value: Any) -> Any:
        return normalize_url(value) if value is not None else None

    @field_validator("published_at", "collected_at", mode="before")
    @classmethod
    def normalize_timestamp(cls, value: Any) -> Any:
        return parse_timestamp(value)


class VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"\s+", " ", html.unescape(" ".join(self.parts))).strip()


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    parser = VisibleText()
    parser.feed(str(value))
    text = parser.text()
    return text or None


def explicit_model_version(value: str | None) -> str | None:
    """Extract only a clearly named model token already present in source text."""
    if not value:
        return None
    match = re.search(r"\b(?:Qwen\d+(?:\.\d+)?(?:-[A-Za-z0-9]+)+|GPT[-\w.]+|Claude[-\w.]+|Gemini[-\w.]+)\b", value, flags=re.IGNORECASE)
    return match.group(0) if match else None


def normalize_url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("URL must be a non-empty string")
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL must use http or https and include a host")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, parsed.query, ""))


def parse_timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if not isinstance(value, (str, datetime)):
        raise ValueError("timestamp must be an ISO-8601 string")
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def normalize(raw: dict[str, Any]) -> dict[str, Any]:
    """Adapt Step 1's flat records to the contract without inventing facts."""
    excerpt = clean_text(raw.get("evidence_excerpt") or raw.get("reported_outcome"))
    reported_outcome = clean_text(raw.get("reported_outcome"))
    status = raw.get("evidence_status")
    if status == "reported":
        status = "author_reported" if excerpt or reported_outcome else "unreviewed"
    if status is None:
        status = "author_reported" if excerpt or reported_outcome else "unreviewed"
    title = clean_text(raw.get("title")) or ""
    model_version = clean_text(raw.get("model_version")) or explicit_model_version(f"{title} {excerpt or ''}")
    return {
        "schema_version": SCHEMA_VERSION,
        "source": str(raw.get("source", "")).strip().lower(),
        "source_id": str(raw.get("source_id", "")).strip(),
        "title": title,
        "source_url": raw.get("source_url"),
        "published_at": raw.get("published_at"),
        "collected_at": raw.get("collected_at"),
        "project_url": raw.get("project_url"),
        "domain": clean_text(raw.get("domain")) or "",
        "company": clean_text(raw.get("company")),
        "model_version": model_version,
        "reported_outcome": reported_outcome,
        "human_assistance": clean_text(raw.get("human_assistance")) or "unknown",
        "evidence_excerpt": excerpt,
        "evidence_status": status,
        "limitations": clean_text(raw.get("limitations")) or "Unknown; requires review.",
        "extraction_version": EXTRACTION_VERSION,
    }


def validate_records(raw_records: list[Any]) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
    accepted: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    duplicates = 0
    quarantine: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_records):
        if not isinstance(raw, dict):
            quarantine.append({"record_index": index, "reason": "record is not an object", "record": raw})
            continue
        try:
            normalized = normalize(raw)
            validated = EvidenceRecord.model_validate(normalized)
            output = validated.model_dump(mode="json")
            key = (output["source"], output["source_id"])
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            accepted.append(output)
        except (ValueError, TypeError) as error:
            quarantine.append({"record_index": index, "reason": str(error), "record": raw})
    return accepted, duplicates, quarantine


URL_PATTERN = re.compile(r"https?://[^\s<>'\"]+")


def _trim_url(value: str) -> str:
    return value.rstrip(".,;:!?)]}>")


def _is_github_repo(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.netloc.lower().split(":")[0] in {"github.com", "www.github.com"} and len([part for part in parsed.path.split("/") if part]) >= 2


def _link_category(url: str, context: str = "", project_link: bool = False) -> str | None:
    parsed = urlsplit(url)
    host = parsed.netloc.lower()
    path_context = f"{host}{parsed.path}".lower()
    context = context.lower()
    if _is_github_repo(url):
        return "repository"
    if host in {"news.ycombinator.com", "www.ycombinator.com"}:
        return "original_source"
    if any(host_name in host for host_name in ("youtube.com", "youtu.be", "vimeo.com")):
        return "demo"
    if any(word in f"{context} {path_context}" for word in ("demo", "playable", "interactive", "video", "evaluation", "benchmark", "report")):
        return "demo"
    if any(word in path_context for word in ("/article/", "/articles/", "/blog/", "/news/", "/report/", "/reports/", "/paper/")) or re.search(r"/20\d{2}/", parsed.path):
        return "original_source"
    if project_link:
        return "live_site"
    if any(word in context for word in ("live site", "deployed", "website", "web app", "try it", "launch")):
        return "live_site"
    return None


def extract_explicit_links(record: dict[str, Any]) -> dict[str, list[str]]:
    """Collect only URLs present in source fields; never synthesize relationships."""
    links: dict[str, list[str]] = {"original_source": [], "repository": [], "live_site": [], "demo": []}

    def add(category: str, value: Any, context: str = "") -> None:
        if not isinstance(value, str):
            return
        try:
            url = normalize_url(_trim_url(value))
        except ValueError:
            return
        if url not in links[category]:
            links[category].append(url)

    add("original_source", record.get("source_url"))
    project_url = record.get("project_url")
    if isinstance(project_url, str):
        # The project URL is a direct source field. Do not let a nearby word
        # such as "demo" reclassify it; that would blur live site vs demo.
        category = _link_category(project_url, project_link=True)
        if category:
            add(category, project_url, str(record.get("evidence_excerpt") or ""))
    source_text = " ".join(str(record.get(field) or "") for field in ("reported_outcome", "evidence_excerpt"))
    for match in URL_PATTERN.findall(source_text):
        url = _trim_url(match)
        category = _link_category(url, source_text[max(0, source_text.find(match) - 100):source_text.find(match) + 100])
        if category:
            add(category, url, source_text)
    return links


def render_link(link: str, status: str | None) -> str:
    escaped = html.escape(link, quote=True)
    state = html.escape(status or "Not checked", quote=True)
    return f"<a href='{escaped}' rel='noreferrer'>{escaped}</a><small> ({state})</small>"


def render_preview(records: list[dict[str, Any]], path: Path, title: str = "Step 2 validated evidence", link_status: dict[str, str] | None = None) -> None:
    """Render fields and source text separately; escape every untrusted value."""
    rows: list[str] = []
    review_rows: list[str] = []
    link_status = link_status or {}
    shown = ("source", "source_id", "title", "domain", "evidence_status", "company", "model_version", "human_assistance", "reported_outcome", "evidence_excerpt", "source_url")
    for record in records:
        cells = []
        for field in shown:
            value = html.escape(str(record.get(field) if record.get(field) is not None else "unknown"), quote=True)
            if field == "source_url":
                value = f"<a href='{value}' rel='noreferrer'>{value}</a>"
            cells.append(f"<td>{value}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
        links = extract_explicit_links(record)
        links_html = []
        for label, category in (("Original source", "original_source"), ("Repository", "repository"), ("Live site", "live_site"), ("Demo", "demo")):
            values = links[category]
            if values:
                rendered = "<br>".join(render_link(value, link_status.get(value)) for value in values)
            else:
                rendered = "Not provided"
            links_html.append(f"<td><strong>{label}</strong><br>{rendered}</td>")
        capability = html.escape(str(record.get("reported_outcome") or record.get("evidence_excerpt") or "Not provided"), quote=True)
        questions = html.escape("Check whether the result is demonstrated, whether the link is a demo or production deployment, what human work and model/version are documented, and whether the claim is reproducible.", quote=True)
        review_rows.append("<tr>" + f"<td>{html.escape(str(record.get('title') or 'Not provided'), quote=True)}</td><td>{capability}</td>" + "".join(links_html) + f"<td>{html.escape(str(record.get('model_version') or 'Not provided'), quote=True)}</td><td>{html.escape(str(record.get('human_assistance') or 'Not provided'), quote=True)}</td><td>{questions}</td></tr>")
    headings = "".join(f"<th>{html.escape(field)}</th>" for field in shown)
    path.write_text(
        "<!doctype html><meta charset='utf-8'><title>Capability Atlas</title>"
        "<style>body{font:15px system-ui;max-width:1800px;margin:2rem auto}table{border-collapse:collapse;width:100%;margin:1rem 0 3rem}td,th{border:1px solid #ccc;padding:.45rem;text-align:left;vertical-align:top}td{max-width:30rem;overflow-wrap:anywhere}th{position:sticky;top:0;background:#eee}small{color:#555}</style>"
        f"<h1>{html.escape(title)}</h1><p>Links are included only when explicitly present in collected source fields. A reachable URL does not prove production readiness or AI authorship. Unknown means the source did not provide the fact; status is a review state, not a capability score.</p>"
        "<h2>Manual-review table</h2><table><thead><tr><th>Project title</th><th>Reported capability</th><th>Original source</th><th>Repository</th><th>Live site</th><th>Demo</th><th>Model if stated</th><th>Human involvement if stated</th><th>Questions to check</th></tr></thead><tbody>"
        f"{''.join(review_rows)}</tbody></table><h2>Validated evidence and source text</h2>"
        f"<table><thead><tr>{headings}</tr></thead><tbody>{''.join(rows)}</tbody></table>\n",
        encoding="utf-8",
    )


JSON_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Capability Atlas Evidence Record",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "source", "source_id", "title", "source_url", "collected_at", "domain", "evidence_status", "limitations", "extraction_version"],
    "properties": {
        "schema_version": {"const": SCHEMA_VERSION},
        "source": {"type": "string", "minLength": 1},
        "source_id": {"type": "string", "minLength": 1},
        "title": {"type": "string", "minLength": 1},
        "source_url": {"type": "string", "format": "uri"},
        "published_at": {"type": ["string", "null"], "format": "date-time"},
        "collected_at": {"type": "string", "format": "date-time"},
        "project_url": {"type": ["string", "null"], "format": "uri"},
        "domain": {"type": "string", "minLength": 1},
        "company": {"type": ["string", "null"]},
        "model_version": {"type": ["string", "null"]},
        "reported_outcome": {"type": ["string", "null"]},
        "human_assistance": {"type": ["string", "null"]},
        "evidence_excerpt": {"type": ["string", "null"]},
        "evidence_status": {"enum": list(EvidenceStatus.__args__)},
        "limitations": {"type": "string", "minLength": 1},
        "extraction_version": {"type": "string", "minLength": 1},
    },
}


if __name__ == "__main__":
    print(json.dumps(JSON_SCHEMA, indent=2))
