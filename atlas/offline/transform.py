"""Decode verified payloads into evidence and source-specific rows."""
import csv
from datetime import datetime, timezone
import io
import json
import zipfile

import yaml

from scripts.evidence_schema import validate_records

MAX_EXPANDED = 128 * 1024 * 1024


def csv_rows(stream):
    with io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
        reader = csv.reader(text, strict=True)
        header = [name.strip() for name in next(reader, [])]
        if not header or not all(header) or len(set(header)) != len(header):
            raise ValueError("invalid CSV header")
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError("invalid CSV width")
            yield dict(zip(header, row))


def evidence(name, data, fetched):
    if name == "repositories.json":
        items = data["items"]
    elif name == "algolia.json":
        items = data["hits"]
    else:
        items = [data]
    if not isinstance(items, list):
        raise ValueError("expected item list")
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("expected item object")
        if name == "repositories.json":
            row = dict(source="github", source_id=item["id"], title=item["full_name"],
                       source_url=item["html_url"], project_url=item["html_url"],
                       published_at=item.get("created_at"), evidence_excerpt=item.get("description"))
        else:
            key = item["objectID"] if name == "algolia.json" else item["id"]
            published = item.get("created_at")
            if "time" in item:
                published = datetime.fromtimestamp(item["time"], timezone.utc)
            row = dict(source="hacker_news", source_id=key, title=item.get("title"),
                       source_url=f"https://news.ycombinator.com/item?id={key}",
                       published_at=published, evidence_excerpt=item.get("story_text") or item.get("text"))
        if row["source_id"] is None:
            raise ValueError("missing source id")
        row.update(collected_at=fetched, domain="unknown", evidence_status="unreviewed",
                   limitations="Discovery only; outcome unverified.")
        accepted, _, rejected = validate_records([row])
        if rejected:
            yield "rejected", rejected[0]
        else:
            yield "evidence", accepted[0]


def rows(meta, body):
    name = meta["path"]
    if name == "benchmark_data.zip":
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            members = [m for m in archive.infolist() if m.filename.lower().endswith(".csv")]
            if not members or sum(m.file_size for m in members) > MAX_EXPANDED:
                raise ValueError("missing or oversized Epoch CSV data")
            for member in members:
                with archive.open(member) as stream:
                    for row in csv_rows(stream):
                        yield "epoch", dict(member=member.filename, fields=row)
    elif name.endswith(".csv"):
        for row in csv_rows(io.BytesIO(body)):
            yield "inbox", dict(filename=meta["inbox_name"], fields=row)
    elif name == "polyglot_leaderboard.yml":
        if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(body)):
            raise ValueError("unexpected YAML alias")
        board = yaml.safe_load(body)
        if not isinstance(board, list) or not all(isinstance(r, dict) for r in board):
            raise ValueError("invalid leaderboard")
        for row in board:
            yield "aider", row
    else:
        data = json.loads(body)
        if name == "topstories.json":
            if not isinstance(data, list) or not all(type(key) is int for key in data):
                raise ValueError("invalid top stories")
            for rank, key in enumerate(data, 1):
                yield "ranking", dict(rank=rank, source_id=str(key))
        elif name == "verified.json":
            if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
                raise ValueError("invalid submission listing")
            for row in data:
                yield "swebench", row
        else:
            yield from evidence(name, data, meta["fetched_at"])
