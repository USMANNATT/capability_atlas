"""Internal read-only state exporter and local Grafana notification log."""
import os
import time
from atlas.common import source_health, source_states
from aiohttp import web
from prometheus_client import CollectorRegistry, Gauge, generate_latest, CONTENT_TYPE_LATEST
import psycopg

QUERIES = {
    "pipeline_batches": ("status", "SELECT status,count(*) FROM batches GROUP BY status"),
    "pipeline_records": ("source tier", "SELECT source,source_tier,count(*) FROM records GROUP BY 1,2"),
    "pipeline_claims": ("domain", "SELECT domain,count(*) FROM claims GROUP BY domain"),
    "pipeline_processing_errors": ("stage", "SELECT stage,count(*) FROM processing_errors GROUP BY stage")
}


async def scrape(request):
    reg = CollectorRegistry()
    def gauge(key, labels=()):
        return Gauge(key,key.replace("_"," "),labels,registry=reg)
    expected = int(os.getenv("EXPECTED_WORKERS","4"))
    gauge("expected_workers").set(expected)
    roster = gauge("worker_expected", ["worker"])
    for number in range(1, expected + 1):
        roster.labels(f"worker-{number}").set(1)
    states = list(source_states())
    for key in ("success","changed","checked","due","interval","duration","runs_ok","runs_failed","unchanged"):
        suffix = "_seconds" if key in ("duration","interval") else (
            "_timestamp_seconds" if key in ("success","changed","checked","due") else "")
        metric = gauge("source_"+key+suffix,["source"])
        for item in states:
            metric.labels(item["source"]).set(item[key] or 0)
    health = gauge("source_health",["source"])
    codes = {"disabled":-1,"waiting":0,"healthy":1,"delayed":2,"failed":3}
    for item in states:
        health.labels(item["source"]).set(codes[source_health(item,time.time())])
    up = gauge("pipeline_state_up")
    if os.getenv("ATLAS_PROJECT") == "atlas-demo":
        # Synthetic records are append-only. Each committed batch already records
        # its actual inserts, excluding duplicates, updates and invalid rows.
        try:
            async with await psycopg.AsyncConnection.connect(connect_timeout=2,
                    options="-c default_transaction_read_only=on -c statement_timeout=800") as db:
                await db.execute("SELECT 1")
                up.set(1)
                totals = await (await db.execute("""SELECT
                    count(*) FILTER (WHERE status='done'),
                    count(*) FILTER (WHERE status='failed'),
                    (SELECT coalesce(sum(inserted),0) FROM batch_counts)
                    FROM batches""")).fetchone()
                batches = gauge("pipeline_batches", ["status"])
                batches.labels("done").set(totals[0])
                batches.labels("failed").set(totals[1])
                gauge("demo_records_stored").set(totals[2])
        except psycopg.Error as exc:
            print("Demo state query failed:", type(exc).__name__, flush=True)
        return web.Response(body=generate_latest(reg),headers={"Content-Type":CONTENT_TYPE_LATEST})

    try:
        async with await psycopg.AsyncConnection.connect(connect_timeout=2,
                options="-c default_transaction_read_only=on -c statement_timeout=2000") as db:
            for name,(labels,query) in QUERIES.items():
                metric = gauge(name,labels.split())
                if name == "pipeline_batches":
                    for status in ("pending","processing","done","failed"):
                        metric.labels(status)
                async for *keys,count in await db.execute(query):
                    metric.labels(*keys).set(count)
            row = await (await db.execute("""SELECT
                coalesce(extract(epoch FROM now()-min(updated_at)),0),
                coalesce((SELECT calls FROM claim_requests WHERE day=current_date),0)
                FROM batches WHERE status='pending'""")).fetchone()
            gauge("oldest_pending_batch_age_seconds").set(row[0])
            gauge("ai_daily_calls_used").set(row[1])
            totals = [gauge("source_records_"+field,["source"])
                      for field in ("fetched","inserted","updated","skipped")]
            for metric in totals:
                for item in states:
                    metric.labels(item["source"])
            async for source,*values in await db.execute("""
                    SELECT source,sum(fetched),sum(inserted),sum(updated),sum(skipped)
                    FROM batch_counts JOIN batches USING(batch_id)
                    WHERE source <> 'mixed' GROUP BY source"""):
                for metric,value in zip(totals,values):
                    metric.labels(source).set(value)
            up.set(1)
    except psycopg.Error:
        pass
    return web.Response(body=generate_latest(reg),headers={"Content-Type":CONTENT_TYPE_LATEST})


async def notify(request):
    data = await request.json()
    for alert in data.get("alerts",[]):
        print(alert.get("status"),alert["labels"].get("alertname"),flush=True)
    return web.Response()


if __name__ == "__main__":
    app = web.Application()
    app.router.add_get("/metrics",scrape)
    app.router.add_post("/alerts",notify)
    web.run_app(app,port=9101,access_log=None)
