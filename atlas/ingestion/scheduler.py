"""Independent source loops sharing the existing raw staging/outbox protocol."""
from contextlib import contextmanager
import fcntl
import gzip
import json
import os
from pathlib import Path
import re
import signal
import threading
import time
from urllib.parse import urlencode
from uuid import uuid4

from atlas.common import DATA, digest, now, source_config
from atlas.ingestion import ingest
from atlas.metrics import Ingestion

CONFIG = source_config()
ENDPOINTS = {
    "huggingface": ("huggingface.json","https://huggingface.co/api/models"),
    "stackexchange": ("stackexchange.json","https://api.stackexchange.com/2.3/search"),
    "arxiv": ("arxiv.xml","https://export.arxiv.org/api/query"),
}
DEMO = {"huggingface":60, "stackexchange":90, "arxiv":120}


def settings(source):
    demo = os.getenv("ATLAS_INGEST_DEMO") == "1"
    if demo:
        return DEMO.get(source,0), True
    seconds = int(os.getenv(f"ATLAS_INTERVAL_{source.upper()}") or CONFIG[source]["seconds"])
    floor = {"stackexchange":60,"arxiv":4,"github":60}.get(source,1)
    if seconds and seconds < floor:
        raise ValueError("interval below safe minimum")
    return seconds, False


def urls(source):
    if source in ENDPOINTS:
        name, endpoint = ENDPOINTS[source]
        return {name:endpoint+"?"+urlencode(CONFIG[source]["params"], doseq=True)}
    def group(name):
        if name.startswith("repositories"):
            return "github"
        return {"verified.json":"swebench","polyglot_leaderboard.yml":"aider",
                "benchmark_data.zip":"epoch"}.get(name,"hn")
    return {name:url for name,url in ingest.SOURCES.items() if group(name)==source}


def fixture(source, seq):
    """Never contact a provider in demo mode. Alternate changes and repeats."""
    n = (seq+1)//2
    if os.getenv("ATLAS_DEMO_FAIL") == source:
        raise TimeoutError("simulated")
    if source == "huggingface":
        return json.dumps([dict(id=f"demo/coder-{n}",likes=n,downloads=n*20,
                                cardData=dict(license="mit"),trendingScore=n)]).encode()
    if source == "stackexchange":
        return json.dumps(dict(items=[dict(question_id=n,title=f"Demo AI tool {n}",
            link=f"https://stackoverflow.com/questions/{n}",view_count=n,tags=["ai"],
            score=n,creation_date=1700000000)])).encode()
    return f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <id>https://arxiv.org/abs/demo-{n}v1</id><title>Demo coding agents {n}</title>
        <published>2026-01-01T00:00:00Z</published><author><name>Test author</name></author>
        <summary>Synthetic reference for a local demonstration.</summary></entry></feed>""".encode()


@contextmanager
def lock(path, mode=fcntl.LOCK_EX):
    with path.open("a") as fd:
        fcntl.flock(fd,mode|fcntl.LOCK_NB)
        yield


def expire(staging, days):
    """Only discard explicitly unchanged, unpublished captures after their TTL."""
    if days <= 0:
        return
    for report in staging.glob("*/unchanged.json"):
        folder = report.parent
        if (folder.is_symlink() or not re.fullmatch("[0-9a-f]{32}",folder.name)
                or (folder/"manifest.json").exists() or report.is_symlink()
                or report.stat().st_mtime > time.time()-days*86400):
            continue
        names = [item["path"] for item in json.loads(report.read_bytes())["files"]]
        if any(Path(n).name!=n or n in (".","..") for n in names):
            continue
        for name in names:
            (folder/name).unlink(missing_ok=True)
        report.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()


def observe(source,state,response,body,name=""):
    retry = response.headers.get("Retry-After","")
    if retry.isdigit():
        state["until"] = max(state.get("until",0),time.time()+int(retry))
    if source=="stackexchange":
        raw = gzip.decompress(body) if body.startswith(b"\x1f\x8b") else body
        payload = json.loads(raw)
        state["quota"] = payload.get("quota_remaining")
        wait = max(int(payload.get("backoff",0)), 86400 if state["quota"]==0 else 0)
        state["until"] = max(state.get("until",0),time.time()+wait)
        if "error_id" in payload or not isinstance(payload.get("items"),list):
            raise ValueError("Stack Exchange error")
        # The quota changes even when the actual search results have not.
        return digest(json.dumps(payload["items"],sort_keys=True).encode())
    if source in ("hn","github") and name.startswith(("algolia","repositories")):
        # Timing and pagination metadata change even for identical search hits.
        payload = json.loads(gzip.decompress(body) if body.startswith(b"\x1f\x8b") else body)
        return digest(json.dumps(payload["hits" if source=="hn" else "items"],sort_keys=True).encode())
    if source=="arxiv" and b"/api/errors" in body:
        raise ValueError("arXiv error")
    return digest(body)


def capture(source,staging,inbox,state,report,save_state):
    if state.get("pending"):
        if not re.fullmatch("[0-9a-f]{32}",state["pending"]):
            raise ValueError("invalid pending id")
        folder = staging / state["pending"]
        if (folder/"manifest.json").exists():
            manifest = json.loads((folder/"manifest.json").read_bytes())
            if not (folder/"confirmed.json").exists():
                ingest.deliver(folder,report)
            return manifest
        state.pop("pending")
    folder = staging / uuid4().hex
    folder.mkdir()
    ingest.sync_directory(staging)
    checks = {}
    def get(batch,name,url):
        with report.fetch(source) as stats:
            if state["demo"]:
                body = fixture(source,state["runs_ok"]+1)
                stats["bytes_fetched"] += len(body)
                checks[name] = digest(body)
                return dict(ingest.save(batch/name,body),url=url,status=200)
            def inspect(response,body):
                try:
                    checks[name] = observe(source,state,response,body,name)
                finally:
                    save_state()
            return ingest.request(batch,name,url,stats,inspect)

    seen = set()
    if source=="inbox":
        inbox.mkdir(parents=True,exist_ok=True)
        for path in staging.glob("*/manifest.json"):
            if (path.parent/"confirmed.json").exists():
                for entry in json.loads(path.read_bytes())["files"]:
                    if "inbox_name" in entry:
                        seen.add((entry["inbox_name"],entry["checksum"]))
    files = ingest.collect(folder,inbox,seen,urls(source),get,source=="inbox",report)
    if not files:
        folder.rmdir()
        return None
    fingerprint = digest(json.dumps(checks,sort_keys=True).encode())
    if source!="inbox" and fingerprint==state.get("fingerprint"):
        ingest.marker(folder/"unchanged.json",dict(source=source,files=files))
        return None
    manifest = dict(batch_id=folder.name,source=source,staged_at=now(),files=files,
                    fingerprint=fingerprint,demo=state["demo"])
    state["pending"] = folder.name
    save_state()
    ingest.marker(folder/"manifest.json",manifest)
    ingest.deliver(folder,report)
    return manifest


def once(source, staging, inbox, scheduled=False):
    interval,demo = settings(source)
    if demo and not scheduled and source not in DEMO:
        raise ValueError("source not enabled in demo")
    directory = staging/".schedule"
    directory.mkdir(parents=True,exist_ok=True)
    path = directory/f"{source}.json"
    with lock(staging/".lock",fcntl.LOCK_SH), lock(directory/f"{source}.lock"):
        state = json.loads(path.read_bytes()) if path.exists() else dict(
            runs_ok=0,runs_failed=0,unchanged=0,failures=0)
        def save_state():
            ingest.marker(path,state)
        state.update(interval=interval,demo=demo)
        if scheduled and not interval:
            state.update(status="disabled",due=None)
            save_state()
            return None
        start = time.time()
        if not demo and state.get("until",0)>start and not state.get("pending"):
            state.update(status="backoff",due=state["until"])
            save_state()
            if not scheduled:
                raise RuntimeError(f"{source}: provider cooldown active until {state['due']}")
            return state["due"]
        if not demo and source in ("stackexchange","arxiv","github"):
            state["until"] = start+(4 if source=="arxiv" else 60)
        state.update(status="running",due=start+interval)
        save_state()
        report = Ingestion()
        try:
            manifest = capture(source,staging,inbox,state,report,save_state)
            if manifest:
                state.update(changed=time.time(),fingerprint=manifest["fingerprint"],
                             batch=manifest["batch_id"])
                state.pop("pending",None)
            else:
                state["unchanged"] += 1
            state.pop("error",None)
            state.update(status="ok",success=time.time(),runs_ok=state["runs_ok"]+1,failures=0)
            delay = interval
        except Exception as exc:
            state["failures"] += 1
            state["runs_failed"] += 1
            delay = min(interval or 300, 10 * 2**min(8,state["failures"]-1))
            state.update(status="failed",error=type(exc).__name__)
        state.update(checked=time.time(),duration=time.time()-start,published=report.published,
                     due=max(time.time()+delay,state.get("until",0)))
        save_state()
        print(json.dumps(dict(event="collection",source=source,status=state["status"],
                              published=report.published,due=state["due"],
                              error=state.get("error") if state["status"]=="failed" else None)),flush=True)
        report.report(state["status"]=="ok",state["duration"])
        if not scheduled and state["status"]=="failed":
            raise RuntimeError(f"{source} failed: {state['error']}")
        return state["due"]


def main():
    staging = Path(os.getenv("ATLAS_STAGING",DATA/"staging"))
    inbox = Path(os.getenv("ATLAS_INBOX",DATA/"inbox"))
    staging.mkdir(parents=True,exist_ok=True)
    stop = threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())

    def loop(source):
        while not stop.is_set():
            try:
                due = once(source,staging,inbox,True)
                if due is None:
                    return
                stop.wait(max(1,due-time.time()))
            except Exception as exc:
                print(json.dumps(dict(source=source,error=type(exc).__name__)),flush=True)
                stop.wait(15)

    with lock(staging/".scheduler.lock"):
        threads = [threading.Thread(target=loop,args=(s,)) for s in CONFIG]
        for thread in threads:
            thread.start()
        while not stop.is_set():
            try:
                expire(staging,int(os.getenv("ATLAS_UNCHANGED_DAYS","7")))
            except Exception as exc:
                print(json.dumps(dict(event="retention_error",error=type(exc).__name__)),flush=True)
            stop.wait(86400)
        for thread in threads:
            thread.join()


if __name__=="__main__":
    main()
