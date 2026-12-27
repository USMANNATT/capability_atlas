"""Database boundary for one RabbitMQ delivery."""
import json
import os
from pathlib import Path
import re
import zipfile
import zlib
import csv

from atlas import metrics
import psycopg
from psycopg.types.json import Jsonb
import yaml

from atlas.workers.clean import LIMIT, RULES, clean_batch, source_for, check, utc
from atlas.common import digest

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def migrate(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(124, 1)")
        db.execute("CREATE TABLE IF NOT EXISTS worker_migrations (name text PRIMARY KEY)")
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if db.execute("SELECT 1 FROM worker_migrations WHERE name=%s", (file.name,)).fetchone():
                continue
            db.execute(file.read_text())
            db.execute("INSERT INTO worker_migrations VALUES (%s)", (file.name,))


def envelope(body, message_id):
    event = json.loads(body)
    key = event["batch_id"]
    check(isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key) and key == message_id,
          "bad batch ID")
    check(event["manifest"] == f"{key}/manifest.json", "bad manifest path")
    return key


def read(path):
    check(not path.is_symlink() and path.is_file(), "missing or unsafe staging file")
    return path.read_bytes()


def verified(folder, manifest):
    check(manifest["batch_id"] == folder.name and isinstance(manifest["files"], list),
          "invalid manifest")
    names, payloads = set(), []
    for meta in manifest["files"]:
        name = meta["path"]
        source = source_for(name)
        check(Path(name).name == name and name not in names, "unsafe or duplicate name")
        names.add(name)
        body = read(folder / name)
        check(len(body) == meta["bytes"] and digest(body) == meta["checksum"], "checksum mismatch")
        check(meta.get("status", 200) == 200 and utc(meta["fetched_at"]), "invalid metadata")
        payloads.append((source, meta, body))
    check(names, "empty batch")
    return payloads


UPSERT = """
INSERT INTO records(batch_id,source,source_id,source_tier,title,clean_text,source_url,
 published_at,collected_at,raw_path,evidence_status,domain,details,content_hash)
VALUES (%(batch)s,%(source)s,%(source_id)s,%(source_tier)s,%(title)s,%(clean_text)s,
 %(source_url)s,%(published_at)s,%(collected_at)s,%(raw_path)s,%(evidence_status)s,
 %(domain)s,%(details)s,%(content_hash)s)
ON CONFLICT (source,source_id) DO UPDATE SET
 batch_id=excluded.batch_id, title=excluded.title, clean_text=excluded.clean_text,
 source_url=excluded.source_url,published_at=excluded.published_at,
 collected_at=excluded.collected_at,raw_path=excluded.raw_path,
 evidence_status=excluded.evidence_status,domain=excluded.domain,details=excluded.details, content_hash=excluded.content_hash
WHERE records.collected_at <= excluded.collected_at
  AND records.content_hash IS DISTINCT FROM excluded.content_hash
RETURNING record_id, xmax = 0
"""
ASSESS = """
INSERT INTO assessments(record_id,batch_id,version,domain,company,model_version,result,
 human_help,evidence_status,autonomous_steps,total_steps,evaluation_date,source_tier,
 score,pass_rate,cost,resolve_rate,autonomy_pct,license,source_url,fingerprint)
VALUES (%(rid)s,%(batch)s,%(version)s,%(domain)s,%(company)s,%(model_version)s,%(result)s,
 %(human_help)s,%(evidence_status)s,%(autonomous_steps)s,%(total_steps)s,%(evaluation_date)s,
 %(source_tier)s,%(score)s,%(pass_rate)s,%(cost)s,%(resolve_rate)s,%(autonomy_pct)s,
 %(license)s,%(source_url)s,%(fingerprint)s)
"""


def persist(db, key, attempt, payloads, unique, errors, seen):
    stored = inserted = 0
    with db.transaction():
        with db.cursor() as cur:
            cur.executemany("INSERT INTO batch_files VALUES (%s,%s,%s,%s,%s)",
                            [(key, m["path"], s, m["checksum"], m.get("url")) for s,m,_ in payloads])
            cur.executemany("""INSERT INTO processing_errors(batch_id,stage,reason,attempt)
                               VALUES (%s,'validation',%s,%s)""",
                            [(key, reason, attempt) for reason in errors])
        # Stable ordering prevents concurrent overlapping batches locking rows in reverse order.
        for identity in sorted(unique):
            record, assessment = unique[identity]
            content = {k:v for k,v in record.items() if k not in ("collected_at","raw_path")}
            content_hash = digest(json.dumps([content,assessment],sort_keys=True).encode())
            result = db.execute(UPSERT, dict(record, batch=key, content_hash=content_hash,
                                             details=Jsonb(record["details"]))).fetchone()
            if not result:
                continue
            stored += 1
            inserted += int(result[1])
            if assessment is None:
                continue
            rid = result[0]
            fingerprint = digest(json.dumps(assessment, sort_keys=True).encode())
            last = db.execute("""SELECT version,fingerprint FROM assessments
                WHERE record_id=%s ORDER BY version DESC LIMIT 1""", (rid,)).fetchone()
            if not last or last[1] != fingerprint:
                db.execute(ASSESS, dict(assessment, batch=key, rid=rid, fingerprint=fingerprint,
                                        version=last[0]+1 if last else 1))
        db.execute("INSERT INTO batch_counts VALUES (%s,%s,%s,%s,%s)",
                   (key,seen,inserted,stored-inserted,seen-stored-len(errors)))
        db.execute("UPDATE batches SET status='done', updated_at=now() WHERE batch_id=%s", (key,))
    return stored


def process(db, key, staging):
    # One dedicated autocommit connection per delivery. The session lock survives
    # the processing-status commit and is released even if the process dies.
    db.execute("SELECT pg_advisory_lock(hashtextextended(%s,0))", (key,))
    prior = db.execute("SELECT status,attempts FROM batches WHERE batch_id=%s", (key,)).fetchone()
    if prior and prior[0] in ("done", "failed"):
        return ("duplicate" if prior[0] == "done" else "dead"), 0, 0
    folder = staging / key
    path = f"{key}/manifest.json"
    checksum = collected = None
    source = "mixed"
    stage = "verify"
    attempt = (prior[1] if prior else 0) + 1
    try:
        check(not folder.is_symlink(), "unsafe batch path")
        raw = read(folder / "manifest.json")
        checksum = digest(raw)
        manifest = json.loads(raw)
        check(bool(manifest.get("synthetic")) == (os.getenv("ATLAS_PROJECT") == "atlas-demo"),
              "wrong pipeline")
        collected = utc(manifest["staged_at"])
        payloads = verified(folder, manifest)
        if manifest.get("source") in {item[0] for item in payloads}:
            source = manifest["source"]
        elif len(payloads) == 1:
            source = payloads[0][0]
        db.execute("""INSERT INTO batches(batch_id,source,raw_path,checksum,status,attempts,collected_at)
            VALUES(%s,%s,%s,%s,'processing',%s,%s)
            ON CONFLICT(batch_id) DO UPDATE SET status='processing',attempts=excluded.attempts,
            checksum=excluded.checksum,source=excluded.source,collected_at=excluded.collected_at,
            updated_at=now()""", (key, source, path, checksum, attempt, collected))
        stage = "parse"
        unique, errors, seen = clean_batch(payloads)
        stage = "store"
        stored = persist(db, key, attempt, payloads, unique, errors, seen)
        metrics.worker.skips["invalid"].inc(len(errors))
        metrics.worker.skips["duplicate"].inc(seen-len(errors)-len(unique))
        metrics.worker.skips["older"].inc(len(unique)-stored)
        return "done", seen, stored
    except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError, csv.Error, EOFError,
            RecursionError, RuntimeError, yaml.YAMLError, zipfile.BadZipFile, zlib.error,
            psycopg.DataError, psycopg.IntegrityError) as exc:
        if str(exc) == "checksum mismatch":
            metrics.worker.checksum_failures.inc()
        if isinstance(exc, psycopg.Error):
            metrics.worker.db_errors.inc()
        failed = attempt >= LIMIT["attempts"]
        reason = str(exc) if type(exc).__name__ == "RowError" else type(exc).__name__
        with db.transaction():
            db.execute("""INSERT INTO batches(batch_id,source,raw_path,checksum,status,attempts,collected_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(batch_id) DO UPDATE SET attempts=excluded.attempts,
                status=excluded.status,updated_at=now()""",
                (key, source, path, checksum, "failed" if failed else "pending", attempt, collected))
            db.execute("""INSERT INTO processing_errors(batch_id,stage,reason,attempt)
                          VALUES(%s,%s,%s,%s)""", (key, stage, reason, attempt))
        return ("dead" if failed else "retry"), 0, 0
