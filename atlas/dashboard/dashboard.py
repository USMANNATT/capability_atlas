"""Read-only claims dashboard and change notifications."""
import asyncio
import time
from atlas.common import SOURCE_COUNTS, source_states, source_health
from datetime import datetime
import json
from pathlib import Path

from aiohttp import web
from prometheus_client import Counter, Gauge, Histogram, CollectorRegistry
from atlas import metrics

registry = CollectorRegistry()
connections = Gauge("active_websocket_connections","Open sockets",registry=registry)
sent = Counter("websocket_messages_pushed_total","Refresh notifications",registry=registry)
requests = Counter("http_requests_total","Requests",["route","status"],registry=registry)
elapsed = Histogram("http_request_duration_seconds","HTTP time",["route"],registry=registry)
for route in ("claims","index","asset","other"):
    elapsed.labels(route)
    for code in ("2xx","3xx","4xx","5xx"):
        requests.labels(route,code)


@web.middleware
async def instrument(request, handler):
    if request.path == "/ws":
        with connections.track_inprogress():
            return await handler(request)
    route = {"/":"index","/api/claims":"claims","/api/dashboard":"dashboard"}.get(request.path,
        "asset" if request.path.startswith("/assets/") else "other")
    status = 500
    with elapsed.labels(route).time():
        try:
            response = await handler(request)
            status = response.status
            return response
        except web.HTTPException as exc:
            status = exc.status
            raise
        finally:
            requests.labels(route, f"{status//100}xx").inc()

import psycopg
from psycopg.rows import dict_row

from atlas.aggregation.helpers import FAMILIES, REG
from atlas.workers.clean import DOMAINS
from atlas.workers.store import migrate

WEB = Path(__file__).resolve().parents[2] / "web"


def snapshot(db):
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        run = cur.execute("SELECT * FROM claim_runs ORDER BY run_id DESC LIMIT 1").fetchone()
        cards = {}
        for c in cur.execute("SELECT * FROM claims ORDER BY domain,family"):
            c.update(evidence=[], alternatives=[])
            cards[c["claim_id"]] = c
        for row in cur.execute("""
            SELECT ce.claim_id,ce.role,ce.benchmark,r.record_id,r.source,r.source_url,r.title,
                   r.evidence_status,dm.method AS domain_method, r.collected_at,
                   (SELECT jsonb_agg(jsonb_build_object('date', a.evaluation_date,
                      'score',a.score,'pass_rate',a.pass_rate,'resolve_rate',a.resolve_rate,
                      'url',a.source_url,'review',a.evidence_status,'method',mm.method)
                      ORDER BY a.version)
                    FROM assessments a JOIN model_matches mm ON mm.input=a.model_version
                    JOIN claims c ON c.claim_id=ce.claim_id AND c.family=mm.family
                      AND c.model_version=mm.version
                    WHERE a.record_id=ce.record_id AND a.source_tier=ce.role) AS evaluations
            FROM claim_evidence ce JOIN records r USING(record_id)
            JOIN domain_matches dm USING(record_id) ORDER BY ce.claim_id,r.record_id"""):
            cards[row.pop("claim_id")]["evidence"].append(row)
        for row in cur.execute("""
            SELECT DISTINCT c.claim_id,mm.version,r.record_id,r.source,r.title,r.source_url,r.evidence_status
            FROM records r JOIN assessments a USING(record_id)
            JOIN domain_matches dm USING(record_id) JOIN model_matches mm ON mm.input=a.model_version
            JOIN claims c ON c.domain=dm.domain AND c.family=mm.family AND c.model_version<>mm.version
            WHERE a.source_tier IN ('vendor','independent')
            ORDER BY c.claim_id,mm.version,r.record_id"""):
            cards[row.pop("claim_id")]["alternatives"].append(row)
        trending = cur.execute("""SELECT topic,count(DISTINCT record_id) AS mentions,
            jsonb_agg(DISTINCT jsonb_build_object('record_id',record_id,'title',title,
              'source_url',source_url,'source',source,'evidence_status',evidence_status)) AS evidence
            FROM records
            CROSS JOIN LATERAL jsonb_array_elements_text(
              CASE WHEN jsonb_typeof(details->'topics')='array' THEN details->'topics'
              WHEN domain IS NOT NULL THEN jsonb_build_array(domain)
              ELSE '[]'::jsonb END) topic
            WHERE source_tier='community' GROUP BY topic ORDER BY mentions DESC,topic""").fetchall()
        community = {name: [] for name in DOMAINS}
        for item in cur.execute("""
            WITH recent AS (
              SELECT coalesce(details->>'search_field',domain) AS field,
                     source,title,source_url,published_at,collected_at,
                     row_number() OVER (
                       PARTITION BY coalesce(details->>'search_field',domain), source
                       ORDER BY published_at DESC NULLS LAST, collected_at DESC, record_id DESC
                     ) AS position
              FROM records WHERE source_tier='community' AND source IN ('hn','github')
            )
            SELECT field,source,title,source_url,published_at,collected_at
            FROM recent WHERE position <= 4 ORDER BY source,position"""):
            field = item.pop("field")
            if field in community:
                community[field].append(item)
        domains = {name:[] for name in DOMAINS}
        for card in cards.values():
            domains[card["domain"]].append(card)
        counts = dict(db.execute(SOURCE_COUNTS).fetchall())
        sources = [dict(item,records=counts.get(item["source"],0),health=source_health(item,time.time()))
                   for item in source_states()]
        references = cur.execute("""
            SELECT DISTINCT ON (source) source,title,source_url,published_at,details
            FROM records WHERE source IN ('stackexchange','huggingface','arxiv')
            ORDER BY source,collected_at DESC,published_at DESC NULLS LAST,record_id DESC""").fetchall()
        return dict(sources=sources,references=references,domains=domains, community=community, families={k:v["company"] for k,v in FAMILIES.items()},
                    minimum=REG["min_evidence"],trending=trending, last_run=run)


def load():
    with psycopg.connect(autocommit=True) as db:
        return snapshot(db)


async def api(request):
    data = await asyncio.to_thread(load)
    return web.json_response(data,dumps=lambda x: json.dumps(x,default=datetime.isoformat))


def read_dashboard(slug):
    with psycopg.connect(autocommit=True) as db:
        return db.execute("SELECT payload,computed_at FROM dashboard_snapshots WHERE domain=%s",
                          (slug,)).fetchone()


async def dashboard_api(request):
    slug = request.query.get("domain","overview")
    try:
        row = await asyncio.to_thread(read_dashboard,slug)
    except psycopg.Error:
        raise web.HTTPServiceUnavailable(text="Dashboard is updating")
    if not row:
        raise web.HTTPNotFound(text="No snapshot")
    return web.json_response(dict(row[0],generated_at=row[1].isoformat()),
                             headers={"Cache-Control":"no-store"})


async def changes(request):
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    async def listen():
        async with await psycopg.AsyncConnection.connect(autocommit=True) as db:
            await db.execute("LISTEN claims_updated")
            await ws.send_str("refresh")
            sent.inc()
            async for _ in db.notifies():
                await ws.send_str("refresh")
                sent.inc()

    async def listen_until_disconnect():
        try:
            await listen()
        except psycopg.Error:
            await ws.close(code=1011)

    task = asyncio.create_task(listen_until_disconnect())
    try:
        async for _ in ws:
            pass
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return ws


async def index(request):
    return web.FileResponse(WEB/"index.html")


def app():
    server = web.Application(middlewares=[instrument])
    server.router.add_get("/",index)
    server.router.add_static("/assets",WEB)
    server.router.add_get("/api/claims",api)
    server.router.add_get("/api/dashboard",dashboard_api)
    server.router.add_get("/ws",changes)
    return server


if __name__ == "__main__":
    with psycopg.connect(autocommit=True) as db:
        migrate(db)
    metrics.serve(registry)
    web.run_app(app(),port=8080,access_log=None)
