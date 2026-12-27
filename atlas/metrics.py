"""Process-local telemetry. Pushes are best effort, never a success condition."""
from contextlib import contextmanager
import os
import re
import socket
import time

from prometheus_client import (CollectorRegistry, Counter, Gauge, Histogram,
                               pushadd_to_gateway, start_http_server)


def replica():
    project = os.getenv("ATLAS_PROJECT")
    if project:
        for i in range(1, 33):
            try:
                if socket.gethostbyname(f"{project}-worker-{i}") == socket.gethostbyname(socket.gethostname()):
                    return f"worker-{i}"
            except OSError:
                continue
    try:
        name = socket.gethostbyaddr(socket.gethostbyname(socket.gethostname()))[0]
        match = re.search(r"worker[-_](\d+)(?:\.|$)", name)
        if match:
            return "worker-" + match[1]
    except OSError:
        pass
    return "worker-unknown"


class Worker:
    def __init__(self, name):
        self.registry = CollectorRegistry()
        def metric(cls, key, **kwargs):
            return cls(key, key.replace("_", " "), ["worker"], registry=self.registry,
                       **kwargs).labels(name)
        for key in ("batches_processed", "batches_failed", "batches_retried",
                    "batches_dead_lettered", "rows_written", "checksum_failures",
                    "duplicate_deliveries", "db_errors"):
            setattr(self, key, metric(Counter, key + "_total"))
        if os.getenv("ATLAS_PROJECT") == "atlas-demo":
            from pathlib import Path
            group = Path("/sys/fs/cgroup")
            if (group/"cpu.stat").exists() and (group/"memory.current").exists():
                cpu = metric(Gauge, "demo_cpu_seconds")
                cpu.set_function(lambda: int(dict(line.split() for line in
                    (group/"cpu.stat").read_text().splitlines())["usage_usec"])/1e6)
                metric(Gauge, "demo_memory_bytes").set_function(
                    lambda: int((group/"memory.current").read_text()))
        self.busy = metric(Gauge, "worker_busy")
        self.success = metric(Gauge, "worker_last_success_timestamp_seconds")
        metric(Gauge, "worker_started_timestamp_seconds").set_to_current_time()
        self.duration = metric(Histogram, "batch_processing_seconds",
                               buckets=(.01,.05,.1,.25,.5,1,2,5,10,20,30,45,60,120))
        Gauge("worker_info", "Build", ["worker","version"], registry=self.registry).labels(
            name, os.getenv("ATLAS_VERSION","1")).set(1)
        skips = Counter("records_skipped_total", "Skipped input rows", ["worker","reason"],
                        registry=self.registry)
        self.skips = {k:skips.labels(name,k) for k in ("invalid","duplicate","older")}

    def result(self, outcome, rows):
        if outcome == "done":
            self.batches_processed.inc()
            self.rows_written.inc(rows)
            self.success.set_to_current_time()
        elif outcome == "duplicate":
            self.duplicate_deliveries.inc()
        else:
            self.batches_failed.inc()
            if outcome == "retry":
                self.batches_retried.inc()
            else:
                self.batches_dead_lettered.inc()


worker = Worker("worker-unknown")
ai = CollectorRegistry()
calls = Counter("ai_calls_total","Requests and cached answers",["model","status"],registry=ai)
latency = Histogram("ai_call_latency_seconds","Request time",registry=ai,
                    buckets=(.1,.5,1,2,5,10,15,30))
unavailable = Counter("ai_503_total","Service unavailable",registry=ai)
hits = Counter("ai_cache_hits_total","Answers reused",registry=ai)
rejected = Counter("ai_rejected_total","Verification failures",["reason"],registry=ai)
breaker = Gauge("ai_circuit_breaker_open","Breaker in latest helper",registry=ai)
active = Gauge("ai_active_model","Most recent route",["model"],registry=ai)
cap = Gauge("ai_daily_cap","Daily request budget",registry=ai)
for route in ("primary","fallback"):
    active.labels(route)
    for status in ("ok","failed","retry"):
        calls.labels(route,status)
calls.labels("cache","cached")
for reason in ("sentence","domain","name","format"):
    rejected.labels(reason)


def cache(n):
    hits.inc(n)
    calls.labels("cache","cached").inc(n)


def serve(registry):
    try:
        start_http_server(9101, registry=registry)
    except OSError:
        print('{"event":"metrics_listener_failed"}',flush=True)


def push(job, values, source=None):
    gateway = os.getenv("PUSHGATEWAY_URL")
    if not gateway:
        return
    registry = CollectorRegistry()
    try:
        for key, value in values.items():
            Gauge(key,key.replace("_"," "),registry=registry).set(value)
        # POST replaces supplied families only, retaining last success after failure.
        pushadd_to_gateway(gateway, job=job, registry=registry,
                           grouping_key={"source":source} if source else {}, timeout=2)
    except Exception:
        print('{"event":"metrics_push_failed"}',flush=True)


def finish(job, ok, duration, **values):
    now = time.time()
    values.update({job+"_last_run_timestamp_seconds":now, job+"_last_run_success":int(ok),
                   job+"_duration_seconds":duration})
    if ok:
        values[job+"_last_success_timestamp_seconds"] = now
    push(job, values)


class Ingestion:
    def __init__(self):
        self.sources = {}
        self.published = 0

    @contextmanager
    def fetch(self, source):
        data = self.sources.setdefault(source, dict(fetch_success=1, fetch_duration_seconds=0,
                                                    bytes_fetched=0))
        start = time.monotonic()
        try:
            yield data
        except BaseException:
            data["fetch_success"] = 0
            raise
        finally:
            data["fetch_duration_seconds"] += time.monotonic()-start

    def report(self, ok, duration):
        for source, data in self.sources.items():
            if data["fetch_success"]:
                data["fetch_last_success_timestamp_seconds"] = time.time()
            data["source_batches_published"] = self.published
            push("sources", data, source)
        finish("ingestion", ok, duration, batches_published=self.published)
