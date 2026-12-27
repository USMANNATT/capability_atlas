"""Build a consistent snapshot of per-domain claims from attributed assessments."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
import sys
import time

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import requests
from atlas import metrics
from atlas.aggregation import snapshots

from atlas.workers.clean import DOMAINS, domain_for
from atlas.aggregation.helpers import FAMILIES, REG, Helper, ai_match, match, phrases
from atlas.workers.store import migrate

SCHEDULE = REG["schedule"]
INPUT = """
SELECT a.assessment_id,a.record_id,a.model_version,a.evaluation_date,a.source_tier,
 a.score,a.pass_rate,a.resolve_rate,a.autonomous_steps,a.total_steps,
 coalesce(r.domain,a.domain) AS domain,r.source,r.title,r.clean_text,r.details,r.source_id,r.batch_id,
 a.evidence_status AS review,coalesce(a.source_url,r.source_url) AS url,bf.checksum
FROM assessments a JOIN records r USING(record_id)
LEFT JOIN batch_files bf ON bf.batch_id=r.batch_id AND bf.raw_path=r.raw_path
WHERE a.source_tier IN ('independent','vendor') AND a.source_tier=r.source_tier
ORDER BY a.record_id,a.version
"""


def classify(rows, ai):
    names = {r["model_version"] for r in rows if r["model_version"]}
    mapped = {s:(*pair,"rule") for s in names if (pair:=match(s))}
    missing = names - mapped.keys()
    for name, obj in ai.classify("name", missing).items():
        pair = ai_match(name, obj)
        if name in missing and pair:
            mapped[name] = (*pair, "ai")
    domains, pending = {}, {}
    for r in rows:
        rid = r["record_id"]
        context = " ".join(filter(None,[r["title"], r["details"].get("member"),
                                       r["details"].get("benchmark"), r["clean_text"]]))
        domain = r["domain"] or domain_for(context)
        if domain in DOMAINS:
            domains[rid] = domain, "rule"
        elif not r["domain"] and context.strip():
            pending[rid] = context[:REG["ai"]["max_chars"]]
    answers = ai.classify("domain", set(pending.values()))
    for rid, text in pending.items():
        label = answers.get(text, {}).get("domain")
        if rid not in domains and isinstance(label,str) and label in DOMAINS:
            domains[rid] = label, "ai"
    stats = {}
    for kind, mapping, total in (("names",mapped,len(names)),("domains",domains,len({r["record_id"] for r in rows}))):
        counts = Counter(v[-1] for v in mapping.values())
        stats[kind] = dict(rule=counts["rule"], ai=counts["ai"], unmatched=total-len(mapping))
    return mapped, domains, stats


def measure(row):
    details = row["details"]
    name = details.get("benchmark") or details.get("member")
    metric = details.get("metric")
    column = "score"
    if row["source"] in REG["sources"]:
        default, column = REG["sources"][row["source"]]
        name = name or default
        metric = metric or column
    name = REG["benchmark_aliases"].get(name, name)
    return name, metric, row[column]


def facts_for(family, version, rows):
    groups = defaultdict(lambda:defaultdict(list))
    dates = []
    for r in rows:
        name, metric, value = measure(r)
        date = r["evaluation_date"]
        if date:
            dates.append(date)
        if not name or not metric or value is None:
            continue
        auto, total = r["autonomous_steps"], r["total_steps"]
        pct = auto / total * 100 if total and auto is not None and 0 <= auto <= total else None
        groups[name,metric][r["source_tier"]].append(dict(
            score=value, date=date.isoformat() if date else None, record_id=r["record_id"],
            assessment_id=r["assessment_id"], autonomy_pct=pct))
    scores = []
    for (name, metric), tiers in sorted(groups.items()):
        item = dict(benchmark=name, metric=metric, gap=None)
        for tier in ("independent","vendor"):
            points = tiers[tier]
            best = max(points, key=lambda p:(p["score"], p["date"] or "",p["assessment_id"]), default=None)
            item[tier+"_best"] = best
            dated = sorted((p for p in points if p["date"]),key=lambda p:(p["date"],p["assessment_id"]))
            trend = None
            if dated and dated[0]["date"] != dated[-1]["date"]:
                trend = dict(change=dated[-1]["score"]-dated[0]["score"], first=dated[0], last=dated[-1])
            item[tier+"_trend"] = trend
        if item["independent_best"] and item["vendor_best"]:
            item["gap"] = item["vendor_best"]["score"]-item["independent_best"]["score"]
        scores.append(item)
    return dict(model=f"{family} {version}", evidence_rows=len({r["record_id"] for r in rows}),
                distinct_sources=len({r["source"] for r in rows}),
                last_evaluation=max(dates).isoformat() if dates else None, benchmarks=scores)


def selections(db, rows, mapped, domains):
    db.execute("""CREATE TEMP TABLE candidates (
        assessment_id bigint, record_id bigint, domain text, family text, version text,
        version_parts integer[]) ON COMMIT DROP""")
    by_id = {}
    with db.cursor().copy("COPY candidates FROM STDIN") as copy:
        for r in rows:
            rid = r["record_id"]
            if rid not in domains or r["model_version"] not in mapped:
                continue
            family, version, _ = mapped[r["model_version"]]
            parts = [int(x) for x in version.split()[0].rstrip("o").split(".")]
            by_id[r["assessment_id"]] = r
            copy.write_row((r["assessment_id"], rid, domains[rid][0],family,version,parts))
    groups = defaultdict(list)
    result = db.execute("""
      WITH sizes AS (
        SELECT domain,family,version,version_parts,count(DISTINCT record_id) AS n
        FROM candidates GROUP BY domain,family,version,version_parts
      ), chosen AS (
        SELECT DISTINCT ON (domain,family) domain,family,version,n
        FROM sizes ORDER BY domain,family,(n >= %s) DESC,version_parts DESC,n DESC,version
      )
      SELECT domain,family,version,assessment_id FROM candidates JOIN chosen
        USING(domain,family,version) ORDER BY domain,family,assessment_id
    """,(REG["min_evidence"],))
    for domain,family,version,aid in result:
        groups[domain,family,version].append(by_id[aid])
    return groups


def rebuild(db, helper, started):
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        db.execute("SET LOCAL TIME ZONE 'UTC'")
        if snapshots.DEMO:
            # Scope both the assessment and community scans before fetching into Python.
            db.execute("""CREATE TEMP VIEW records AS SELECT r.* FROM public.records r
                WHERE batch_id IN (SELECT batch_id FROM batches WHERE status='done'
                ORDER BY updated_at DESC,batch_id LIMIT 10)""")
        with db.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(INPUT).fetchall()
        snapshots.enrich(rows)
        names, domains, stats = classify(rows,helper)
        db.execute("DELETE FROM domain_matches")
        db.execute("DELETE FROM model_matches")
        with db.cursor() as cur:
            cur.executemany("INSERT INTO model_matches VALUES(%s,%s,%s,%s)",
                            [(k,*v) for k,v in names.items()])
            cur.executemany("INSERT INTO domain_matches VALUES(%s,%s,%s)",
                            [(k,*v) for k,v in domains.items()])
        insufficient = 0
        keep = []
        groups = selections(db,rows,names,domains)
        for (domain, family, version), evidence in groups.items():
            facts = facts_for(family,version,evidence)
            ready = facts["evidence_rows"] >= REG["min_evidence"]
            insufficient += int(not ready)
            sentence, source = (phrases(facts)[0], "template") if ready else (None,None)
            status = "ready" if ready else "insufficient_evidence"
            result = db.execute("""
                INSERT INTO claims(domain,family,model_version,status,facts,claim_text,text_source,text_status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(domain,family) DO UPDATE SET
                    model_version=excluded.model_version,status=excluded.status,facts=excluded.facts,
                    claim_text=excluded.claim_text,text_source=excluded.text_source,
                    text_status=excluded.text_status,computed_at=now()
                WHERE (claims.model_version,claims.status,claims.facts,claims.claim_text,claims.text_source)
                    IS DISTINCT FROM (excluded.model_version,excluded.status,excluded.facts,excluded.claim_text,excluded.text_source)
                RETURNING claim_id""",(domain,family,version,status,Jsonb(facts),sentence,source,
                                        "verified" if ready else "withheld")).fetchone()
            cid = result[0] if result else db.execute(
                "SELECT claim_id FROM claims WHERE domain=%s AND family=%s",(domain,family)).fetchone()[0]
            keep.append(cid)
            links = {r["record_id"]:(r["source_tier"],measure(r)[0]) for r in evidence}
            db.execute("DELETE FROM claim_evidence WHERE claim_id=%s AND NOT(record_id=ANY(%s))",
                       (cid,list(links)))
            with db.cursor() as cur:
                cur.executemany("""INSERT INTO claim_evidence VALUES(%s,%s,%s,%s)
                    ON CONFLICT(claim_id,record_id) DO UPDATE SET role=excluded.role, benchmark=excluded.benchmark""",
                    [(cid,rid,*values) for rid,values in links.items()])
        db.execute("DELETE FROM claims WHERE NOT(claim_id=ANY(%s))",(keep,))
        history = defaultdict(list)
        for r in rows:
            if r["source_tier"]=="independent" and r["model_version"] in names and r["record_id"] in domains:
                history[domains[r["record_id"]][0],names[r["model_version"]][0]].append(r)
        projection = snapshots.write(db,helper,groups,measure,history)
        if snapshots.DEMO:
            db.execute("DROP VIEW pg_temp.records")
        duration = time.monotonic()-started
        db.execute("INSERT INTO claim_runs(duration,written,failed,stats) VALUES(%s,%s,false,%s)",
                   (duration,len(keep),Jsonb(stats)))
        db.execute("NOTIFY claims_updated")
        return dict(snapshots=projection,insufficient=insufficient,duration=duration,written=len(keep),failed=False,stats=stats)


def publish_metrics(report):
    url = os.getenv("PUSHGATEWAY_URL")
    if url:
        counters = dict(last_run_seconds=time.time(),duration_seconds=report["duration"],
                        written=report["written"],failed=int(report["failed"]))
        if "snapshots" in report:
            counters.update({"snapshot_"+k:v for k,v in report["snapshots"].items()})
            counters["snapshot_last_success_timestamp_seconds"] = time.time()
        try:
            requests.post(url.rstrip("/")+"/metrics/job/atlas_claims", timeout=SCHEDULE["push_timeout"],
                         data="".join(f"atlas_claims_{k} {v}\n" for k,v in counters.items()),
                         headers={"Content-Type":"text/plain"}).raise_for_status()
        except requests.RequestException:
            print('{"event":"metrics_push_failed"}',flush=True)


def run():
    start = time.monotonic()
    report = dict(duration=0,written=0,failed=True)
    try:
        with psycopg.connect(autocommit=True) as db:
            migrate(db)
            if not db.execute("SELECT pg_try_advisory_lock(124,2)").fetchone()[0]:
                return True
            try:
                report = rebuild(db,Helper(db),start)
            except Exception:
                db.execute("INSERT INTO claim_runs(duration,written,failed,stats) VALUES(%s,0,true,'{}')",
                           (time.monotonic()-start,))
                raise
    except Exception as exc:
        report.update(duration=time.monotonic()-start,error=type(exc).__name__)
    print(json.dumps(dict(event="aggregation", **report)),flush=True)
    metrics.finish("aggregation", not report["failed"], report["duration"],
                   claims_written=report["written"],
                   claims_insufficient_evidence=report.get("insufficient",0))
    publish_metrics(report)
    return not report["failed"]


def schedule():
    metrics.serve(metrics.ai)
    previous, last = None, 0
    while True:
        try:
            with psycopg.connect(autocommit=True) as db:
                migrate(db)
                watermark = db.execute("SELECT count(*), max(updated_at) FROM batches WHERE status='done'").fetchone()
            if previous != watermark or time.monotonic()-last >= SCHEDULE["refresh_seconds"]:
                if run():
                    previous, last = watermark, time.monotonic()
        except psycopg.Error as exc:
            print(json.dumps(dict(event="scheduler_retry",error=type(exc).__name__)),flush=True)
        time.sleep(SCHEDULE["poll_seconds"])


if __name__ == "__main__":
    if "--schedule" in sys.argv:
        schedule()
    else:
        sys.exit(0 if run() else 1)
