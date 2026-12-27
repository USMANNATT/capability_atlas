"""One raw batch per invocation, with a filesystem outbox on shared storage."""
import fcntl
import time
from atlas import metrics
import json
import os
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import pika
import requests

from atlas.common import DATA, UA, digest, discovery_searches, now

FIREBASE = "https://hacker-news.firebaseio.com/v0"
GITHUB = "https://api.github.com"
SOURCES = {
    "algolia.json": "https://hn.algolia.com/api/v1/search_by_date?" + urlencode(
        {"query": "SWE-bench", "tags": "story", "hitsPerPage": 20}),
    "topstories.json": FIREBASE + "/topstories.json",
    "repositories.json": GITHUB + "/search/repositories?" + urlencode(
        {"q": "llm-agent", "sort": "stars", "per_page": 20}),
    "verified.json": GITHUB + "/repos/swe-bench/experiments/contents/evaluation/verified",
    "polyglot_leaderboard.yml": (
        "https://raw.githubusercontent.com/Aider-AI/aider/main/"
        "aider/website/_data/polyglot_leaderboard.yml"),
    "benchmark_data.zip": "https://epoch.ai/data/benchmark_data.zip",
}

for filename, _, base, query in discovery_searches():
    params = ({"query": query, "tags": "story", "hitsPerPage": 10}
              if base == "algolia.json" else {"q": query, "sort": "updated", "per_page": 10})
    SOURCES[filename] = SOURCES[base].split("?")[0] + "?" + urlencode(params)


def sync_directory(directory):
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, body):
    with path.open("xb") as output:
        output.write(body)
        output.flush()
        os.fsync(output.fileno())
    return dict(path=path.name, bytes=len(body), checksum=digest(body), fetched_at=now())


def marker(path, value):
    temporary = path.with_name("." + uuid4().hex)
    save(temporary, json.dumps(value, indent=2).encode())
    os.replace(temporary, path)
    sync_directory(path.parent)


telemetry = metrics.Ingestion()


def fetch(batch, name, url):
    source = ("swebench" if name == "verified.json" else
              "github" if url.startswith(GITHUB + "/") else
              "firebase" if url.startswith(FIREBASE) else
              "algolia" if name.startswith("algolia") else
              "epoch" if name.endswith(".zip") else "aider")
    with telemetry.fetch(source) as stats:
        return request(batch, name, url, stats)


def request(batch, name, url, stats, observe=None):
    headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
    if url.startswith(GITHUB + "/") and os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    if name == "huggingface.json" and os.getenv("HF_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["HF_TOKEN"]
    private = {}
    if name == "stackexchange.json" and os.getenv("STACK_EXCHANGE_KEY"):
        private["params"] = {"key":os.environ["STACK_EXCHANGE_KEY"]}
    with requests.get(url, **private, headers=headers, stream=True, timeout=(5, 60),
                      allow_redirects=False) as response:
        body = response.raw.read(decode_content=False)
        stats["bytes_fetched"] += len(body)
        meta = save(batch / name, body)
        meta.update(url=url, status=response.status_code,
                    content_type=response.headers.get("Content-Type"),
                    content_encoding=response.headers.get("Content-Encoding"))
        if response.status_code != 200:
            marker(batch / "http-error.json", meta)
        if observe:
            observe(response, body)
        if response.status_code != 200:
            raise RuntimeError(f"{name}: HTTP {response.status_code}")
        return meta


def collect(batch, inbox, seen, sources=None, get=fetch, scan=True, report=None):
    files = []
    for name, url in (SOURCES if sources is None else sources).items():
        files.append(get(batch, name, url))
        if name == "topstories.json":
            # Only inspect IDs for request routing. Never rewrite the payload.
            ids = json.loads((batch / name).read_bytes())
            if not isinstance(ids, list) or not ids:
                raise ValueError("expected Firebase story IDs")
            for index, item in enumerate(ids[:3]):
                if type(item) is not int or item <= 0:
                    raise ValueError("invalid Firebase story ID")
                files.append(get(batch, f"story-{index}.json", f"{FIREBASE}/item/{item}.json"))

    if not scan:
        return files
    for path in sorted(inbox.iterdir()):
        if path.suffix.lower() != ".csv" or path.is_symlink() or not path.is_file():
            continue
        with (report or telemetry).fetch("inbox") as stats:
            body = path.read_bytes()
            stats["bytes_fetched"] += len(body)
        if (path.name, digest(body)) not in seen:
            meta = save(batch / f"inbox-{len(files)}.csv", body)
            files.append(dict(meta, inbox_name=path.name))
    return files


def publish(event):
    params = pika.URLParameters(os.environ["AMQP_URL"])
    params.socket_timeout = 5
    params.stack_timeout = 15
    params.blocked_connection_timeout = 30
    params.heartbeat = 30
    queue = os.getenv("ATLAS_QUEUE", "atlas.batches")
    if not queue:
        raise ValueError("empty queue name")
    connection = pika.BlockingConnection(params)
    try:
        channel = connection.channel()
        channel.queue_declare(queue=queue, durable=True)
        channel.confirm_delivery()
        # BlockingChannel raises on nack or mandatory return in confirm mode.
        channel.basic_publish(
            exchange="", routing_key=queue, mandatory=True,
            properties=pika.BasicProperties(delivery_mode=2, content_type="application/json",
                                            message_id=event["batch_id"]),
            body=json.dumps(event).encode(),
        )
    finally:
        if connection.is_open:
            connection.close()


def deliver(batch, report=None):
    event = dict(batch_id=batch.name, manifest=f"{batch.name}/manifest.json")
    publish(event)
    (report or telemetry).published += 1
    marker(batch / "confirmed.json", {"confirmed_at": now()})
    print(json.dumps(event), flush=True)


def run(staging, inbox):
    global telemetry
    telemetry = metrics.Ingestion()
    start = time.monotonic()
    ok = False
    try:
        collect_or_resume(staging, inbox)
        ok = True
    finally:
        telemetry.report(ok, time.monotonic()-start)


def collect_or_resume(staging, inbox):
    staging.mkdir(parents=True, exist_ok=True)
    inbox.mkdir(parents=True, exist_ok=True)
    with (staging / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        seen = set()
        prior = None
        for manifest in sorted(staging.glob("*/manifest.json")):
            if not (manifest.parent / "confirmed.json").exists():
                deliver(manifest.parent)
                return
            data = json.loads(manifest.read_bytes())
            if not data.get("source") and (not prior or prior["staged_at"] < data["staged_at"]):
                prior = data
            for entry in data["files"]:
                if "inbox_name" in entry:
                    seen.add((entry["inbox_name"], entry["checksum"]))

        batch = staging / uuid4().hex
        batch.mkdir()
        sync_directory(staging)
        files = collect(batch, inbox, seen)
        if prior and not any("inbox_name" in f for f in files):
            old = {f["path"]:f["checksum"] for f in prior["files"] if "inbox_name" not in f}
            if old == {f["path"]:f["checksum"] for f in files}:
                marker(batch / "unchanged.json",dict(files=files))
                return
        marker(batch / "manifest.json", dict(batch_id=batch.name, staged_at=now(), files=files))
        deliver(batch)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--source")
    args = parser.parse_args()
    staging = Path(os.getenv("ATLAS_STAGING", DATA / "staging"))
    inbox = Path(os.getenv("ATLAS_INBOX", DATA / "inbox"))
    if args.source:
        from atlas.ingestion.scheduler import once
        once(args.source,staging,inbox)
    else:
        run(staging,inbox)
