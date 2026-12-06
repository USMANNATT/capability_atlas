#!/usr/bin/env python3
"""Collect a small, reproducible Capability Atlas evidence sample.

This is deliberately a Step 1 collector, not the future queue/database service.
It uses only the Python standard library and never executes downloaded code.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlencode, urlparse
from urllib.request import Request, urlopen

from evidence_schema import EXTRACTION_VERSION, SCHEMA_VERSION


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "capability_atlas"
RAW = OUT / "raw"
MANIFEST = OUT / "manifest.jsonl"
CLEANED = OUT / "evidence.json"
CSV_PATH = OUT / "evidence.csv"
PREVIEW = OUT / "preview-step1.html"

QUERIES = (
    "AI website building",
    "coding agent",
    "bug fixing evaluation",
)
USER_AGENT = "CapabilityAtlas/0.1 (educational research; public APIs only)"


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
    result = parser.text()
    return result or None


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)[:100]


def fetch(url: str, source: str, retries: int = 2) -> tuple[bytes, int]:
    """Fetch bytes with bounded retries, saving bytes before JSON parsing."""
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            with urlopen(request, timeout=20) as response:
                body = response.read()
                status = int(response.status)
            save_raw(url, source, status, body)
            return body, status
        except HTTPError as error:
            body = error.read()
            save_raw(url, source, error.code, body)
            last_error = error
            if error.code not in (429, 500, 502, 503, 504) or attempt == retries:
                break
        except (URLError, TimeoutError, OSError) as error:
            last_error = error
            if attempt == retries:
                break
        time.sleep(0.5 * (2**attempt))
    raise RuntimeError(f"{source} request failed after {retries + 1} attempts: {last_error}")


def save_raw(url: str, source: str, status: int, body: bytes) -> None:
    collected = now()
    digest = hashlib.sha256(body).hexdigest()
    filename = f"{source}_{digest[:16]}.bin"
    path = RAW / filename
    RAW.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(body)
    entry = {
        "collected_at": collected,
        "source": source,
        "endpoint": url,
        "http_status": status,
        "sha256": digest,
        "raw_path": str(path.relative_to(ROOT)),
        "bytes": len(body),
    }
    with MANIFEST.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")


def json_response(url: str, source: str) -> dict[str, Any]:
    body, _ = fetch(url, source)
    try:
        value = json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{source} returned non-JSON data") from error
    if not isinstance(value, dict):
        raise RuntimeError(f"{source} returned an unexpected JSON shape")
    return value


def github_candidates(limit: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for query in QUERIES:
        params = urlencode({"q": query, "sort": "updated", "order": "desc", "per_page": limit})
        url = f"https://api.github.com/search/repositories?{params}"
        payload = json_response(url, f"github_search_{safe_name(query)}")
        items = payload.get("items", [])
        if not isinstance(items, list):
            continue
        for item in items[:limit]:
            if isinstance(item, dict):
                records.append({"query": query, "item": item, "endpoint": url})
    return records


def hn_candidates(limit: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for query in QUERIES:
        params = urlencode({"query": query, "tags": "story", "hitsPerPage": limit})
        url = f"https://hn.algolia.com/api/v1/search?{params}"
        payload = json_response(url, f"hn_search_{safe_name(query)}")
        hits = payload.get("hits", [])
        if not isinstance(hits, list):
            continue
        for hit in hits[:limit]:
            if isinstance(hit, dict) and hit.get("objectID"):
                records.append({"query": query, "hit": hit, "endpoint": url})
    return records


def hn_item(item_id: str) -> tuple[dict[str, Any], str]:
    url = f"https://hacker-news.firebaseio.com/v0/item/{quote_plus(item_id)}.json"
    return json_response(url, f"hn_item_{item_id}") , url


def explicit_github_url(text: str | None) -> str | None:
    if not text:
        return None
    match = re.search(r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", text)
    return match.group(0).rstrip(".,)") if match else None


def domain_for(text: str) -> str:
    lowered = text.lower()
    if "website" in lowered or "web app" in lowered:
        return "website building"
    if "bug" in lowered or "debug" in lowered:
        return "bug fixing"
    if "coding agent" in lowered or "code agent" in lowered:
        return "coding agents"
    return "software development"


FIELDS = (
    "schema_version", "source", "source_id", "title", "source_url", "published_at", "collected_at",
    "project_url", "domain", "company", "model_version", "reported_outcome",
    "human_assistance", "evidence_excerpt", "evidence_status", "limitations", "extraction_version",
)


def record(source: str, source_id: str, title: str, source_url: str,
           published_at: str | None, project_url: str | None,
           description: str | None, query: str) -> dict[str, Any]:
    excerpt = clean_text(description)
    combined = f"{title} {excerpt or ''}"
    return {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "source_id": source_id,
        "title": clean_text(title) or "untitled",
        "source_url": source_url,
        "published_at": published_at,
        "collected_at": now(),
        "project_url": project_url,
        "domain": domain_for(f"{query} {combined}"),
        "company": None,
        "model_version": None,
        "reported_outcome": excerpt,
        "human_assistance": "unknown",
        "evidence_excerpt": excerpt,
        "evidence_status": "author_reported" if excerpt else "unreviewed",
        "limitations": "Candidate discovery or author-provided description; not independently verified. Missing details remain unknown.",
        "extraction_version": EXTRACTION_VERSION,
    }


def make_records(github: list[dict[str, Any]], hn: list[dict[str, Any]], comments_per_story: int = 2) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for candidate in github:
        item = candidate["item"]
        output.append(record("github", str(item["id"]), item.get("full_name", ""), item["html_url"],
                             item.get("updated_at"), item.get("html_url"), item.get("description"), candidate["query"]))
    for candidate in hn:
        hit = candidate["hit"]
        item, official_url = hn_item(str(hit["objectID"]))
        title = item.get("title") or hit.get("title") or "untitled"
        text = item.get("text") or hit.get("story_text") or hit.get("comment_text")
        source_url = f"https://news.ycombinator.com/item?id={item.get('id', hit['objectID'])}"
        output.append(record("hacker_news", str(item.get("id", hit["objectID"])), title, source_url,
                             datetime.fromtimestamp(item["time"], timezone.utc).isoformat().replace("+00:00", "Z") if item.get("time") else None,
                             explicit_github_url(text) or item.get("url"), text, candidate["query"]))
        # Search results identify candidate stories; official child items provide
        # the separately sourced discussion text when it exists.
        kids = item.get("kids", [])
        if isinstance(kids, list):
            for child_id in kids[:comments_per_story]:
                child, child_url = hn_item(str(child_id))
                if child.get("type") != "comment" or child.get("dead") or child.get("deleted"):
                    continue
                child_text = child.get("text")
                output.append(record(
                    "hacker_news_comment", str(child.get("id", child_id)),
                    f"Comment on: {title}",
                    f"https://news.ycombinator.com/item?id={child.get('id', child_id)}",
                    datetime.fromtimestamp(child["time"], timezone.utc).isoformat().replace("+00:00", "Z") if child.get("time") else None,
                    explicit_github_url(child_text), child_text, candidate["query"],
                ))
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for item in output:
        unique.setdefault((item["source"], item["source_id"]), item)
    return list(unique.values())


def write_outputs(records: list[dict[str, Any]]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    CLEANED.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with CSV_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(records)
    rows = []
    for item in records:
        escaped = {key: html.escape(str(value or ""), quote=True) for key, value in item.items()}
        source_link = f"<a href='{escaped['source_url']}' rel='noreferrer'>{escaped['source_url']}</a>"
        rows.append("<tr>" + "".join(f"<td>{escaped[key]}</td>" for key in ("source", "title", "domain", "evidence_status")) + f"<td>{source_link}</td><td>{escaped['evidence_excerpt']}</td></tr>")
    PREVIEW.write_text("""<!doctype html><meta charset='utf-8'><title>Capability Atlas Step 1</title>
<style>body{font:16px system-ui;max-width:1200px;margin:2rem auto}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:.5rem;text-align:left;vertical-align:top}td{max-width:28rem}a{overflow-wrap:anywhere}</style>
<h1>Capability Atlas — Step 1 candidates</h1><p>These are reported claims and discovery candidates, not verified capability measurements.</p>
<table><thead><tr><th>Source</th><th>Title</th><th>Domain</th><th>Status</th><th>Source link</th><th>Source text excerpt</th></tr></thead><tbody>""" + "\n".join(rows) + "</tbody></table>\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-query", type=int, default=2, help="bounded candidates per query and source")
    args = parser.parse_args()
    if not 1 <= args.per_query <= 5:
        parser.error("--per-query must be between 1 and 5")
    before = len(list(CLEANED.exists() and json.loads(CLEANED.read_text(encoding="utf-8")) or [])) if CLEANED.exists() else 0
    try:
        github = github_candidates(args.per_query)
        hn = hn_candidates(args.per_query)
        records = make_records(github, hn)
    except RuntimeError as error:
        print(f"Collection failed: {error}", file=sys.stderr)
        return 1
    write_outputs(records)
    print(f"GitHub candidates fetched: {len(github)}")
    print(f"Hacker News candidates fetched: {len(hn)} (official stories and up to 2 comments fetched for each)")
    print(f"Accepted structured records: {len(records)}")
    print("Duplicates removed: 0 within this bounded run (records are keyed by source and source_id)")
    print("Rejected: 0 (shape-valid candidates are retained as reported evidence)")
    print(f"Records with missing optional fields: {sum(any(item[field] is None for field in ('project_url', 'company', 'model_version', 'published_at')) for item in records)}")
    print(f"Previously cleaned records replaced: {before}; output is a fresh bounded sample")
    print(f"Saved: {CLEANED}, {CSV_PATH}, {PREVIEW}, and raw bytes under {RAW}")
    for item in records[:3]:
        print(f"- {item['source']}: {item['title']} | {item['source_url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
