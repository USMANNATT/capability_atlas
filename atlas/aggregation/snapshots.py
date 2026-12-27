"""Dashboard projection. No request-time scoring or inference."""
from collections import defaultdict
import csv
import zlib
from decimal import Decimal
import io
import json
import math
import os
import re
import time
import zipfile

import yaml
from psycopg.types.json import Jsonb
from atlas.common import DATA, digest
from atlas.workers.clean import CONFIG, LIMIT
from atlas.aggregation.helpers import AI, REG

CFG = yaml.safe_load((CONFIG/"benchmarks.yaml").read_text())
STYLE = yaml.safe_load((CONFIG/"families.yaml").read_text())
FIELDS = CFG["domains"]
DEMO = os.getenv("ATLAS_PROJECT") == "atlas-demo"


def enrich(rows):
    # Workers retained only one scorer. Join missing primary columns by exact
    # Epoch member + row id, never by model name or by position in the file.
    archives = defaultdict(list)
    for r in rows:
        d = r["details"]
        name = d.get("benchmark") or d.get("member") or REG["sources"].get(r["source"],[None])[0]
        for slug, spec in FIELDS.items():
            if REG["benchmark_aliases"].get(name,name) != spec["benchmark"]:
                continue
            r["domain"] = r["domain"] or slug
            if spec.get("staged") and d.get("member")==spec["benchmark"] and r["source"]=="epoch" and d.get("metric")!=spec["metric"]:
                archives[r["batch_id"],d["member"],spec["metric"],r["checksum"]].append(r)
    for (batch,member,metric,checksum), group in archives.items():
        if not re.fullmatch("[a-f0-9]{32}",batch):
            continue
        try:
            body = (DATA/"staging"/batch/"benchmark_data.zip").read_bytes()
            if digest(body) != checksum:
                continue
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                if z.getinfo(member).file_size > LIMIT["archive_bytes"]:
                    continue
                with z.open(member) as f:
                    lookup = {member+":"+x["id"]:x.get(metric) for x in
                              csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig"))}
            for r in group:
                raw = lookup.get(r["source_id"])
                if raw:
                    try:
                        value = float(raw)
                    except ValueError:
                        continue
                    if math.isfinite(value):
                        r["primary"] = value
        except (KeyError,OSError,zipfile.BadZipFile,csv.Error,UnicodeError,zlib.error,EOFError):
            continue


def display(value, unit):
    if value is None or not math.isfinite(value):
        return None
    if unit == "proportion":
        return float(Decimal(str(value))*100) if 0 <= value <= 1 else None
    if unit == "percent" and not 0 <= value <= 100:
        return None
    return value


def family_result(family, version, rows, spec, measure):
    sources, points = [], defaultdict(list)
    unit = "%" if spec["unit"] in ("proportion","percent") else spec["unit"]
    sign = 1 if spec["higher_is_better"] else -1
    for r in rows:
        tier = r["source_tier"]
        if tier not in ("independent","vendor"):
            continue
        name, metric, raw = measure(r)
        date = r["evaluation_date"]
        split = r["details"].get("split") or None
        source = dict(record_id=r["record_id"],assessment_id=r["assessment_id"],tier=tier,
                      source=r["source"],title=r["title"],date=date.isoformat() if date else None,
                      review_status=r["review"],url=r["url"],benchmark=name,scorer=metric,
                      raw_value=raw,split=split)
        if "primary" in r:
            source["other_scorer"] = dict(name=metric,value=raw)
            metric,raw = spec["metric"],r["primary"]
            source.update(scorer=metric,raw_value=raw)
        sources.append(source)
        if (name,metric) != (spec["benchmark"],spec["metric"]):
            continue
        value = display(raw,spec["unit"])
        if value is not None:
            source.update(value=value,unit=unit)
            points[tier].append(source)

    def best(items):
        if not items:
            return None
        p = max(items,key=lambda x:(sign*x["value"],x["date"] or "",x["assessment_id"]))
        ids = sorted({x["record_id"] for x in items if (x["value"],x["split"])==(p["value"],p["split"])})
        return dict(value=p["value"],date=p["date"],unit=unit,record_ids=ids,split=p["split"])

    ind, vendor = best(points["independent"]), best(points["vendor"])
    gap = None
    if ind and vendor and unit=="%" and ind["split"] and ind["split"]==vendor["split"]:
        gap = float(Decimal(str(vendor["value"]))-Decimal(str(ind["value"])))
    quarters = defaultdict(list)
    excluded = 0
    for p in points["independent"]:
        if not p["date"]:
            excluded += 1
            continue
        d = p["date"]
        quarters[int(d[:4])*4+(int(d[5:7])-1)//3].append(p)
    timeline, running = [], []
    if len(quarters)>=2:
        for q in range(min(quarters),max(quarters)+1):
            running.extend(quarters[q])
            winner = best(running)
            timeline.append(dict(quarter=f"{q//4}Q{q%4+1}",value=winner["value"],record_ids=winner["record_ids"]))
    n = len({x["record_id"] for x in sources})
    evidence = dict(records=n,sources=len({x["source"] for x in sources}),
                    tiers=sorted({x["tier"] for x in sources}),
                    label=CFG["evidence"][max(k for k in CFG["evidence"] if k<=n)])
    return dict(id=family,**STYLE[family],version=version,independent=ind,vendor=vendor,
                evidence=evidence,gap_points=gap,timeline=timeline,undated=excluded),sources


def summary(ai, facts, fingerprint, fallback):
    result = dict(text=fallback,source="template",status="disabled")
    if not ai.key:
        return result
    # A closed grammar binds every model and number together. Comparisons are
    # permitted only when exactly equal to the computed ranking statement.
    allowed = [fallback]
    for item in facts["models"]:
        if item["independent"]:
            allowed.append(f'Independent tests report {item["independent"]} for {item["model"]}.')
    key = ai.cache_key("domain-summary",fingerprint)
    cached = ai.db.execute("SELECT answer FROM claim_cache WHERE key=%s",(key,)).fetchone()
    answer = cached[0] if cached else ai.ask(
        "Write one simple sentence as a JSON string, at most 45 words. Use exactly "
        "'Independent tests report {independent} for {model}.' copying a non-null pair "
        "from models, or copy ranking. No other claims.",facts)
    if isinstance(answer,str) and answer in allowed and len(answer.split())<=45:
        if not cached:
            ai.save(key,answer)
        return dict(text=answer,source="ai",status="verified")
    result["status"] = "unavailable" if answer is None else "rejected"
    return result


def trends(counts):
    result = []
    for topic,current,prior in counts:
        current,prior = int(current or 0),int(prior)
        if not current or 0 < prior < 5:
            continue
        result.append(dict(topic=topic,current=current,previous=prior,is_new=not prior,
                           change_pct=(current-prior)*100/prior if prior else None))
    return sorted(result,key=lambda x:(-x["current"],x["topic"]))[:4]


def discussions(db,ai):
    rows = db.execute("""SELECT record_id,title,details->'topics',clean_text FROM records
        LEFT JOIN community_topics USING(record_id) WHERE source_tier='community'
        AND topic IS NULL ORDER BY record_id""").fetchall()
    tags, pending = [], defaultdict(list)
    for rid,title,topics,text in rows:
        context = " ".join([*(topics or []),title or "",text or ""])
        label = next((k for k,words in CFG["topics"].items()
                      if any(re.search(r'\b'+re.escape(w)+r'\b',context,re.I) for w in words)),None)
        if label:
            tags.append((rid,label,"rule"))
        elif context.strip():
            pending[context[:AI["max_chars"]]].append(rid)
    for text,obj in ai.classify("topic",set(pending)).items():
        label = obj.get("topic")
        if isinstance(label,str) and label in CFG["topics"]:
            tags.extend((rid,label,"ai") for rid in pending[text])
    with db.cursor() as cur:
        cur.executemany("INSERT INTO community_topics VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",tags)
    db.execute("DELETE FROM topic_mentions WHERE topic=ANY(%s)",(list(CFG["topics"]),))
    db.execute("""INSERT INTO topic_mentions
        SELECT topic,source,date_trunc('week',coalesce(published_at,collected_at)),count(*)
        FROM records JOIN community_topics USING(record_id) WHERE source_tier='community'
        AND topic=ANY(%s) AND coalesce(published_at,collected_at)<=now()
        GROUP BY 1,2,3""",(list(CFG["topics"]),))
    counts = db.execute("""SELECT topic,
        sum(count) FILTER(WHERE window_start=date_trunc('week',now())),
        coalesce(sum(count) FILTER(WHERE window_start=date_trunc('week',now())-interval '7 days'),0)
        FROM topic_mentions WHERE topic=ANY(%s) GROUP BY topic""",(list(CFG["topics"]),))
    result = trends(counts)
    for t in result:
        t["records"] = [dict(record_id=i,url=url,date=d.isoformat(),title=title) for i,url,d,title in db.execute("""
            SELECT record_id,source_url,coalesce(published_at,collected_at),title FROM records
            JOIN community_topics USING(record_id) WHERE topic=%s AND source_tier='community'
            AND coalesce(published_at,collected_at) BETWEEN date_trunc('week',now())-interval '7 days' AND now()
            ORDER BY record_id""",(t["topic"],))]
    return result


def project(slug, groups, measure, history=None):
    spec = FIELDS[slug]
    families, sources = [], {}
    for (domain,family,version), rows in groups.items():
        if domain != slug:
            continue
        result, sources[family] = family_result(family,version,rows,spec,measure)
        if history and (domain,family) in history:
            past, references = family_result(family,version,history[domain,family],spec,measure)
            result.update(timeline=past["timeline"],undated=past["undated"])
            selected = {x["assessment_id"] for x in sources[family]}
            sources[family].extend(dict(x,historical=True) for x in references
                                   if x["assessment_id"] not in selected and "value" in x)
        families.append(result)
    sign = -1 if spec["higher_is_better"] else 1
    families.sort(key=lambda f: (not f["independent"],sign*f["independent"]["value"] if f["independent"] else 0,f["id"]))
    all_rows = [r for group in sources.values() for r in group if not r.get("historical")]
    tiles = dict(families=len(families),records=len({r["record_id"] for r in all_rows}),
                 independent_sources=len({r["source"] for r in all_rows if r["tier"]=="independent"}))
    ranking = "Not enough evidence yet for an independent comparison."
    models = []
    for f in families:
        item = f["independent"]
        score = format(Decimal(str(item["value"])).quantize(Decimal("0.01"),rounding="ROUND_DOWN").normalize(),"f")+("" if item["unit"]=="%" else " ")+item["unit"] if item else None
        models.append(dict(model=f["name"]+" "+f["version"],independent=score))
    if models and models[0]["independent"]:
        best = models[0]
        ranking = f'Independent tests report {best["independent"]} for {best["model"]} on {spec["name"]}.'
    gaps = [f["gap_points"] for f in families if f["gap_points"] is not None]
    gap = (f"Company scores are higher in {sum(g>0 for g in gaps)} of {len(gaps)} matched comparisons."
           if gaps else "No matched percentage scores with a documented common split.")
    lines = sum(bool(f["timeline"]) for f in families)
    timeline = f'{lines} families have results in multiple quarters; {sum(f["undated"] for f in families)} undated results excluded.'
    return dict(domain=dict(slug=slug,name=spec["field"],benchmark=spec),families=families,
                tiles=tiles,sources=sources,includes_demo_data=DEMO,
                insights=dict(ranking=ranking,gap=gap,timeline=timeline)),models


def write(db,ai,groups,measure,history=None):
    started = time.monotonic()
    trending = discussions(db,ai)
    snapshots = {k:project(k,groups,measure,history) for k in FIELDS}
    domains = [dict(slug=k,name=v["field"],models_count=len(snapshots[k][0]["families"]))
               for k,v in FIELDS.items()]
    now = db.execute("SELECT clock_timestamp()").fetchone()[0]
    changed = 0
    overview = dict(domains=domains,default_domain=CFG["default"],includes_demo_data=DEMO)
    snapshots["overview"] = overview,None
    for slug,(payload,models) in snapshots.items():
        if models is not None:
            payload.update(trending=trending)
        fingerprint = digest(json.dumps(payload,sort_keys=True,allow_nan=False).encode())
        old = db.execute("SELECT facts_hash,changed_at FROM dashboard_snapshots WHERE domain=%s",(slug,)).fetchone()
        same = old and old[0]==fingerprint
        changed_at = old[1] if same else now
        changed += int(not same)
        if models is not None:
            payload["domains"] = domains
            payload["tiles"].update(last_checked=now.isoformat(),last_changed=changed_at.isoformat())
            ranking = payload["insights"]["ranking"]
            payload["summary"] = summary(ai,dict(models=models,ranking=ranking,field=slug),fingerprint,ranking)
        db.execute("""INSERT INTO dashboard_snapshots VALUES(%s,%s,%s,%s,%s)
            ON CONFLICT(domain) DO UPDATE SET payload=excluded.payload,facts_hash=excluded.facts_hash,
            computed_at=excluded.computed_at,changed_at=excluded.changed_at""",
            (slug,Jsonb(payload),fingerprint,now,changed_at))
    return dict(duration_seconds=time.monotonic()-started,written=len(snapshots),facts_changed=changed)
