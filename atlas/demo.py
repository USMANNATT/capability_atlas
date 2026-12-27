"""Live demo entry point. No real credentials, providers or host staging."""
import fcntl
import json
import os
from pathlib import Path
import random
import runpy
import signal
import sys
import threading
import time
from uuid import uuid4

import psycopg
from prometheus_client import CollectorRegistry, Gauge, start_http_server

from atlas.common import DATA, now, source_config
from atlas.ingestion import ingest
from atlas.metrics import Ingestion

ROOT = DATA / "staging"
FILES = ("algolia.json", "repositories.json", "huggingface.json", "polyglot_leaderboard.yml")


def guard(role):
    expected = dict(ATLAS_PROJECT="atlas-demo", PGHOST="postgres", PGDATABASE="atlas_demo",
                    PGUSER="synthetic", ATLAS_AI="false", PUSHGATEWAY_URL="http://pushgateway:9091")
    if role not in ("dashboard", "state", "claims"):
        expected.update(ATLAS_QUEUE="synthetic.batches",
                        AMQP_URL="amqp://synthetic:local-demo-only@rabbitmq:5672/demo")
    if any(os.getenv(k) != v for k,v in expected.items()) or any(
            os.getenv(k) for k in ("DATABASE_URL","PGHOSTADDR","PGSERVICE","AI_API_KEY","ATLAS_STAGING")):
        raise SystemExit("Refusing non-demo settings; use compose.demo.yml with -p atlas-demo")


def bounded(name, default, low, high):
    value = int(os.getenv(name, default))
    if not low <= value <= high:
        raise ValueError(f"{name} must be {low}..{high}")
    return value


def payloads(key, seed, sequence, maximum, invalid):
    rand = random.Random(f"{seed}:{sequence}")
    stories, repos, models, scores = [], [], [], []
    for i in range(rand.randint(max(4,maximum//2), maximum)):
        tag = f"synthetic-{key}-{i}"
        url = "https://example.invalid/" + tag
        value = rand.randrange(1, 1000)
        if rand.randrange(100) < invalid:
            stories.append({"synthetic":True})
        elif i % 4 == 0:
            stories.append(dict(objectID=str(int(key,16)*10000+i),title="Show HN: Synthetic web agent "+tag,
                                points=value,num_comments=value//5,url=url))
        elif i % 4 == 1:
            repos.append(dict(full_name="synthetic/"+tag,html_url=url,stargazers_count=value,
                              topics=["synthetic","coding-agent"],description="Synthetic coding tool"))
        elif i % 4 == 2:
            models.append(dict(id="synthetic/"+tag,likes=value,downloads=value*30))
        else:
            scores.append(dict(dirname=tag,model="Synthetic GPT 4 web development",url=url,
                               pass_rate_2=value/10,cost=value/100))
    for record in stories + repos + models + scores:
        record["synthetic"] = True
    return dict(zip(FILES, [dict(hits=stories),dict(items=repos),models,scores]))


def stage(key, data, poison):
    folder = ROOT/key
    folder.mkdir()
    ingest.sync_directory(ROOT)
    files = []
    for name, rows in data.items():
        meta = ingest.save(folder/name,json.dumps(rows).encode())
        files.append(dict(meta,url="https://example.invalid/synthetic",status=200))
    # Exercise verification without mutating any staged payload.
    if poison:
        files[0]["checksum"] = "0"*64
    ingest.marker(folder/"manifest.json", dict(batch_id=key,staged_at=now(),files=files,synthetic=True))


def capture_count():
    return sum(len(p.name)==32 and p.name.startswith("de") and p.is_dir()
               for p in ROOT.iterdir())


def prune(db, keep, latest):
    # Serialize with claim computation. Affected claims must be recomputed,
    # not left pointing at missing evidence or displaying an expired score.
    if not db.execute("SELECT pg_try_advisory_xact_lock(124,2)").fetchone()[0]:
        return 0
    candidates = db.execute("""SELECT batch_id FROM batches
        WHERE status='done' AND batch_id ~ '^de[0-9a-f]{30}$'
        ORDER BY updated_at DESC, batch_id OFFSET %s""",(keep,)).fetchall()
    keys = []
    for (key,) in reversed(candidates):
        if key == latest:
            continue
        folder = ROOT/key
        if folder.is_symlink():
            continue
        if folder.exists():
            manifest = folder/"manifest.json"
            if not (folder/"confirmed.json").is_file() or not manifest.is_file():
                continue
            data = json.loads(manifest.read_bytes())
            if data.get("synthetic") is not True or data.get("batch_id") != key:
                continue
        # Older versions already expired the raw capture, but kept its DB rows.
        keys.append(key)
        if len(keys) == 50:
            break
    if not keys:
        return 0
    db.execute("""DELETE FROM claims WHERE claim_id IN (
        SELECT e.claim_id FROM claim_evidence e JOIN records r USING(record_id)
        WHERE r.batch_id=ANY(%s))""",(keys,))
    for table in ("assessments","records","processing_errors","batch_files","batch_counts","batches"):
        db.execute(f"DELETE FROM {table} WHERE batch_id=ANY(%s)",(keys,))
    # Before commit: on interruption the DB still lists the batch for retry.
    for key in keys:
        folder = ROOT/key
        if folder.exists():
            for name in (*FILES,"confirmed.json","manifest.json"):
                (folder/name).unlink(missing_ok=True)
            folder.rmdir()
    return len(keys)


def maintain(stop, keep, state):
    guard("generate")
    while not stop.is_set():
        delay = 60
        try:
            with psycopg.connect(connect_timeout=2, autocommit=True) as db:
                if db.execute("SELECT current_database()").fetchone()[0] != "atlas_demo":
                    raise RuntimeError("Not the demo database")
                for table, column in (("claim_evidence","record_id"),("assessments","batch_id")):
                    db.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS demo_{table}_retention ON {table}({column})")
                db.execute("DELETE FROM claim_runs WHERE run_id < (SELECT max(run_id)-500 FROM claim_runs)")
                with db.transaction():
                    removed = prune(db, keep, state.get("last"))
                if removed:
                    print("Expired completed demo batches:", removed, flush=True)
                    delay = 1
        except (psycopg.Error, OSError, ValueError) as exc:
            print("Retention deferred:", type(exc).__name__, flush=True)
            delay = 10
        stop.wait(delay)


def generate():
    interval = bounded("DEMO_INTERVAL",10,1,3600)
    maximum = bounded("DEMO_MAX_ROWS",80,4,500)
    backlog = bounded("DEMO_MAX_BATCHES",500,1,20000)
    keep = bounded("DEMO_KEEP",300,1,20000)
    burst = bounded("DEMO_BURST",1,1,100)
    invalid = bounded("DEMO_INVALID_PERCENT",0,0,100)
    seed = os.getenv("DEMO_SEED","42")
    lock = (ROOT/".generator").open("a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    schedule = ROOT/".schedule"
    schedule.mkdir(exist_ok=True)
    active = {"hn", "github", "huggingface", "aider"}
    for source in source_config().keys() - active:
        ingest.marker(schedule/f"{source}.json", dict(demo=True,status="disabled"))
    path = ROOT/"progress.json"
    state = json.loads(path.read_bytes()) if path.exists() else dict(count=0)
    reg = CollectorRegistry()
    count = Gauge("demo_generated_total","Confirmed unique batches",registry=reg)
    due = Gauge("demo_next_timestamp_seconds","Next scheduled generation",registry=reg)
    running = Gauge("demo_running","Generator accepting work",registry=reg)
    count.set(state["count"])
    start_http_server(9101,registry=reg)
    stop = threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    command = ROOT/"command.json"
    deadline = 0
    threading.Thread(target=maintain,args=(stop,keep,state),daemon=True).start()
    while not stop.is_set():
        try:
            # Reserve room for retained history. Resume even an interrupted
            # capture at capacity: it already owns its staging directory.
            if not state.get("pending") and capture_count() >= keep + backlog:
                running.set(0)
                due.set(0)
                stop.wait(5)
                continue
            running.set(1)
            if command.exists() and not state.get("remaining"):
                action,n = json.loads(command.read_bytes())
                if action=="duplicate" and state.get("last"):
                    key = state["last"]
                    ingest.publish(dict(batch_id=key,manifest=f"{key}/manifest.json"))
                elif action!="duplicate":
                    state.update(action=action,remaining=n)
                    ingest.marker(path,state)
                command.unlink()
            if not state.get("remaining") and time.time()<deadline:
                stop.wait(.25)
                continue
            if not state.get("remaining"):
                state.update(action="normal",remaining=burst)
            action = state["action"]
            key = state.setdefault("pending","de"+uuid4().hex[2:])
            ingest.marker(path,state)
            folder = ROOT/key
            start = time.monotonic()
            if not (folder/"manifest.json").exists():
                if folder.exists():
                    # Interrupted before the manifest was durable. Rebuild this private capture.
                    for name in FILES:
                        (folder/name).unlink(missing_ok=True)
                    for tmp in folder.glob(".????????????????????????????????"):
                        tmp.unlink()
                    folder.rmdir()
                stage(key,payloads(key,seed,state["count"],500 if action=="burst" else maximum,
                                   25 if action=="invalid" else invalid),action=="poison")
            report = Ingestion()
            if not (folder/"confirmed.json").exists():
                ingest.deliver(folder,report)
            if action!="poison":
                state["last"]=key
            state.pop("pending")
            state["count"]+=1
            state["remaining"]-=1
            ingest.marker(path,state)
            count.set(state["count"])
            deadline=time.time()+(0 if state["remaining"] else interval)
            due.set(deadline)
            timestamp = time.time()
            for source in active:
                ingest.marker(schedule/f"{source}.json",dict(
                    status="ok",
                    demo=True, interval=interval, checked=timestamp, changed=timestamp,
                    success=timestamp, due=deadline))
            report.report(True,time.monotonic()-start)
        except Exception as exc:
            running.set(0)
            print("Generation retry:",type(exc).__name__,flush=True)
            stop.wait(3)


def main():
    role = sys.argv[1]
    guard(role)
    if role=="generate":
        generate()
    elif role in ("burst","duplicate","poison","invalid"):
        n=int(sys.argv[2]) if len(sys.argv)>2 else 1
        if not 1<=n<=100 or (role!="burst" and n!=1):
            raise SystemExit("Only burst accepts a count (1..100)")
        command = ROOT/"command.json"
        if capture_count() >= bounded("DEMO_KEEP",300,1,20000) + bounded("DEMO_MAX_BATCHES",500,1,20000):
            raise SystemExit("Demo staging full. Start workers and allow cleanup to run; pending and failed batches are protected.")
        if command.exists():
            raise SystemExit("Another demo command is pending. Wait for it to start; no new command accepted.")
        ingest.marker(command,[role,n])
    elif role=="worker":
        from atlas.workers import consumer
        consumer.main()
    else:
        modules={"claims":"atlas.aggregation.claims","dashboard":"atlas.dashboard.dashboard",
                 "state":"atlas.dashboard.telemetry"}
        sys.argv=[role,"--schedule"] if role=="claims" else [role]
        runpy.run_module(modules[role],run_name="__main__")


if __name__=="__main__":
    main()
