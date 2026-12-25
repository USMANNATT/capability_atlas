"""Internal read-only state exporter and local Grafana notification log."""
import os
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
    gauge("expected_workers").set(int(os.getenv("EXPECTED_WORKERS","4")))
    up = gauge("pipeline_state_up")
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
