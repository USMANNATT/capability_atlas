"""Pure worker transformations. No network access or staging writes."""
import csv
import gzip
from atlas.workers.references import papers, reference
from datetime import date, datetime, timezone
from html.parser import HTMLParser
import io
import json
import math
from pathlib import Path, PureWindowsPath
import re
from urllib.parse import urlsplit
import zipfile

from markdown_it import MarkdownIt
import yaml

from atlas.common import digest, discovery_searches

CONFIG = Path(__file__).resolve().parents[2] / "config"
RULES = yaml.safe_load((CONFIG / "worker.yaml").read_bytes())
EPOCH = yaml.safe_load((CONFIG / "epoch.yaml").read_bytes())
LIMIT = RULES["limits"]
DOMAINS = yaml.safe_load((CONFIG / "domains.yaml").read_bytes())
SEARCH_FIELDS = {}
for filename, field, base, _ in discovery_searches():
    if field not in DOMAINS:
        raise ValueError(f"Unknown discovery field: {field}")
    RULES["files"][filename] = RULES["files"][base]
    SEARCH_FIELDS[filename] = field
MARKDOWN = MarkdownIt("commonmark")


class RowError(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise RowError(reason)


def source_for(name):
    if name in RULES["files"]:
        return RULES["files"][name][0]
    for pattern, source in RULES["patterns"].items():
        if re.fullmatch(pattern, name):
            return source
    raise ValueError("unknown staged filename")


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(value):
    if value is None or value == "":
        return None
    parser = Text()
    parser.feed(MARKDOWN.render(string(value)))
    parser.close()
    return " ".join(" ".join(parser.parts).split()) or None


def string(value):
    if value is None:
        return None
    check(isinstance(value, str) and "\x00" not in value, "expected text")
    return " ".join(value.split()) or None


def number(value, integer=False):
    if value is None:
        return None
    check(type(value) in (str, int, float), "invalid number")
    if integer:
        check(str(value).isdigit() and int(value) < 2**63, "invalid count")
        return int(value)
    value = float(value)
    check(math.isfinite(value), "nonfinite number")
    return value


def utc(value):
    if value is None:
        return None
    if type(value) in (float, int):
        stamp = datetime.fromtimestamp(value, timezone.utc)
    else:
        check(isinstance(value, (str, date)), "invalid date")
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).isoformat()


def domain_for(text):
    matches = [name for name, words in DOMAINS.items() if any(
        re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text, re.I)
        for word in words)]
    return matches[0] if len(matches) == 1 else None


def mapped(row, rules):
    return {field: next((row[k] for k in keys if row.get(k) not in (None, "")), None)
            for field, keys in rules.items()}


def normalize(source, row, meta, member=None, license_hint=None):
    check(isinstance(row, dict), "expected object")
    if source in ("stackexchange","huggingface","arxiv"):
        return reference(source,row,meta)
    if source == "swebench" and "metadata" in row:
        check(isinstance(row["metadata"], dict), "invalid metadata")
        row = {**row, **row["metadata"]}
    fields = mapped(row, RULES["fields"].get(source, {}))
    info = mapped(row, RULES["assessment"])
    tier = RULES["tiers"][source]
    status = RULES["default_status"]
    key = fields.get("source_id")
    check(key is None or type(key) in (str, int), "invalid identifier")
    key = string(str(key)) if key is not None else None
    title = string(fields.get("title"))
    url = string(fields.get("url"))
    model = string(fields.get("model_version"))
    text = plain(info["clean_text"])
    details = {}
    if source == "ranking":
        check(type(row["id"]) is int and row["id"] > 0, "invalid ranked ID")
        key = str(row["id"])
        url = RULES["rank_url"] + key
        details["rank"] = row["rank"]
    elif source == "hn":
        check(key and key.isdigit() and title, "missing story ID or title")
        title = re.sub(RULES["hn_prefix"], "", title)
        check(title, "empty title")
        url = url or RULES["hn_item"] + key
        details = {k: number(fields[k], True) for k in ("points", "comments")}
        text = plain(fields["text"])
    elif source == "github":
        check(key and re.fullmatch(r"[^/\s]+/[^/\s]+", key) and url, "invalid repository")
        title, key = key, key.lower()
        topics = fields["topics"]
        check(topics is None or isinstance(topics, list) and all(isinstance(x, str) for x in topics),
              "invalid topics")
        text = plain(fields["readme"]) or plain(fields["description"])
        details = dict(stars=number(fields["stars"], True), topics=topics,
                       last_push=utc(fields["last_push"]), release_count=number(fields["releases"], True))
    elif source == "inbox":
        check(key and title and url, "missing CSV identity")
        status = string(fields["evidence_status"]) or status
        check(status in RULES["statuses"], "invalid review status")
    elif source == "swebench":
        check(key, "missing submission ID")
        title = string(row.get("name")) or key
    elif member in RULES["epoch_reference_tables"]:
        title = string(row.get(RULES["epoch_reference_tables"][member]))
        check(title, "missing reference identifier")
        key = f"{member}:{title}"
        details.update(member=member, license=license_hint)
    elif source in ("epoch", "aider"):
        check(key or model, "missing assessment identity")
        if not key:
            identity = [model] + [row.get(k) for k in RULES["identity_fields"][source]]
            key = digest(json.dumps(identity, default=str).encode())
        title = model
        if member:
            key = f"{member}:{key}"
            details["member"] = member
            details["source_link"] = string(fields.get("source_link"))
            url = details["source_link"]
            metric = EPOCH.get(member)
            if metric and metric in row:
                fields["score"] = row[metric] or None
            else:
                metric = next((k for k in RULES["fields"]["epoch"]["score"]
                               if row.get(k) not in ("", None)), None)
            details["metric"] = metric
    url = url or meta.get("url")
    check(url and urlsplit(url).scheme in ("http", "https") and urlsplit(url).hostname,
          "missing or invalid source URL")
    domain = domain_for(" ".join(filter(None, [title, text, member, *(
        details.get("topics") or [])])))
    if tier == "community" and meta["path"] in SEARCH_FIELDS:
        # Search context groups discussion only. It cannot create an assessment.
        details["search_field"] = SEARCH_FIELDS[meta["path"]]
        domain = domain or details["search_field"]
    record = dict(source=source, source_id=key, source_url=url, title=title, clean_text=text,
                  source_tier=tier, published_at=utc(fields.get("published_at")),
                  evidence_status=status, domain=domain, details=details,
                  raw_path=meta["path"], collected_at=utc(meta["fetched_at"]))
    if tier == "community" or member in RULES["epoch_reference_tables"]:
        return record, None
    counts = mapped(row, RULES["counts"])
    auto = number(counts["autonomous_steps"], True)
    total = number(counts["evaluated_steps"], True)
    pct = None
    if auto is not None and total is not None:
        check(auto <= total, "impossible step counts")
        if total:
            pct = auto / total * LIMIT["percentage"]
    metrics = {k: number(fields.get(k)) for k in ("pass_rate", "resolve_rate", "cost", "score")}
    for k in ("pass_rate", "resolve_rate"):
        check(metrics[k] is None or 0 <= metrics[k] <= LIMIT["percentage"], "invalid rate")
    check(metrics["cost"] is None or metrics["cost"] >= 0, "invalid cost")
    assessment = dict(domain=domain, model_version=model, company=string(info["company"]),
                      result=string(info["result"]), human_help=string(info["human_help"]),
                      source_tier=tier, source_url=url, evidence_status=status,
                      autonomous_steps=auto, total_steps=total, autonomy_pct=pct,
                      evaluation_date=utc(info["evaluation_date"]),
                      license=string(fields.get("license")) or license_hint, **metrics)
    return record, assessment


def csv_items(stream, required=()):
    with io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
        reader = csv.reader(text, strict=True)
        header = [h.strip() for h in next(reader, [])]
        check(header and all(header) and len(header) == len(set(header)), "invalid CSV header")
        check(set(required) <= set(header), "required CSV columns missing")
        for values in reader:
            if values:
                yield dict(zip(header, values)) if len(values) == len(header) else None


def epoch_items(body):
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        members = archive.infolist()
        check(len(members) <= LIMIT["members"] and
              sum(m.file_size for m in members) <= LIMIT["archive_bytes"], "ZIP limit exceeded")
        license_hint = None
        for m in members:
            path = PureWindowsPath(m.orig_filename)
            check(not path.anchor and ".." not in path.parts and "\x00" not in m.orig_filename
                  and (m.external_attr >> 16) & 0o170000 != 0o120000, "unsafe ZIP member")
        if "README.md" in archive.namelist():
            notes = archive.read("README.md").decode("utf8")
            license_hint = next((v for k, v in RULES["license_links"].items() if k in notes), None)
        csvs = [m for m in members if m.filename.lower().endswith(".csv")]
        check(csvs, "no CSV members")
        for member in csvs:
            with archive.open(member) as stream:
                for row in csv_items(stream):
                    yield row, member.filename, license_hint


def items(source, name, body):
    if source == "arxiv":
        yield from papers(body)
        return
    if source == "epoch":
        yield from epoch_items(body)
        return
    if source == "inbox":
        data = csv_items(io.BytesIO(body), RULES["required_csv"])
    else:
        if source == "aider":
            check(not any(isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(body)),
                  "unexpected YAML alias")
            data = yaml.safe_load(body)
        else:
            data = json.loads(body)
            if name not in RULES["files"]:
                data = [data]
            elif key := RULES["files"][name][1]:
                check(isinstance(data, dict) and key in data, "invalid response envelope")
                data = data[key]
        check(isinstance(data, list), "expected array")
    for i, row in enumerate(data, 1):
        if source == "ranking":
            row = {"id": row, "rank": i}
        yield row, None, None


def clean_batch(payloads):
    unique, errors = {}, []
    seen = 0
    for source, meta, body in payloads:
        if body.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
                body = gz.read(LIMIT["archive_bytes"]+1)
            check(len(body)<=LIMIT["archive_bytes"],"oversize compressed response")
        for index, (row, member, hint) in enumerate(items(source, meta["path"], body), 1):
            seen += 1
            try:
                record, assessment = normalize(source, row, meta, member, hint)
                # Reject invalid Unicode and null bytes before entering PostgreSQL.
                encoded = json.dumps([record, assessment], ensure_ascii=False).encode()
                check(b"\\u0000" not in encoded, "invalid text")
                check(len(record["source_id"].encode()) <= LIMIT["id_bytes"], "oversize ID")
                unique.setdefault((source, record["source_id"]), (record, assessment))
            except (ValueError, TypeError, OverflowError, OSError, RecursionError) as exc:
                reason = str(exc) if type(exc) is RowError else type(exc).__name__
                errors.append(f"{meta['path']} {member or ''} row {index}: {reason}")
    return unique, errors, seen
