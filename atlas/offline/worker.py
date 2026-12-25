"""RabbitMQ consumer with atomic per-batch results and durable failure reports."""
import base64
from concurrent.futures import ThreadPoolExecutor, wait
import json
import os
import re
import random
import signal
from threading import Event
import time
import tempfile
import zipfile
import csv
import zlib

import pika
import yaml

from atlas.common import DATA, digest
from atlas.ingestion.ingest import SOURCES, marker, sync_directory
from atlas.offline.transform import rows


class InvalidBatch(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise InvalidBatch(reason)


def read_input(path):
    require(not path.is_symlink(), "symlink in staging")
    for delay in (1, 2, 4, None):
        try:
            path.stat()
            break
        except FileNotFoundError:
            # A missing mount must not turn a whole queue into quarantine.
            if not (path.parent.parent / ".lock").is_file():
                raise
            if delay is None:
                raise InvalidBatch(f"missing staged file {path.name}")
            time.sleep(delay)
    require(path.is_file(), "expected regular file")
    return path.read_bytes()


def records(batch, files):
    seen = set()
    names = set()
    for meta in files:
        name = meta["path"]
        require(name in SOURCES or re.fullmatch(r"story-[0-2]\.json|inbox-[0-9]+\.csv", name),
                "unexpected payload path")
        require(name not in names, "duplicate payload path")
        names.add(name)
        body = read_input(batch / name)
        require(len(body) == meta["bytes"] and digest(body) == meta["checksum"],
                f"integrity mismatch in {name}")
        require(meta.get("status", 200) == 200, f"HTTP error in {name}")
        for kind, row in rows(meta, body):
            if kind == "evidence":
                key = row["source"], row["source_id"]
                if key in seen:
                    continue
                seen.add(key)
            yield dict(kind=kind, path=name, record=row)
    require(names.issuperset(SOURCES) and "story-0.json" in names, "incomplete batch")


def process(body, message_id, staging, output):
    event = json.loads(body)
    key = event["batch_id"]
    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{32}", key)
            and key == message_id, "invalid batch identity")
    require(event["manifest"] == f"{key}/manifest.json", "invalid manifest path")
    batch = staging / key
    require(not batch.is_symlink(), "symlink batch")
    raw = read_input(batch / "manifest.json")
    manifest = json.loads(raw)
    require(manifest["batch_id"] == key and isinstance(manifest["files"], list),
            "invalid manifest")
    dest = output / f"{key}.jsonl"
    header = dict(batch_id=key, manifest_sha256=digest(raw))

    def verify_existing():
        with dest.open("rb") as saved:
            require(json.loads(saved.readline()) == header, "conflicting batch identity")
        sync_directory(output)
        return "replayed"

    if dest.exists():
        return verify_existing()
    # Publish a complete immutable file without overwriting a concurrent winner.
    with tempfile.NamedTemporaryFile(dir=output, mode="w", encoding="utf8") as handle:
        print(json.dumps(header), file=handle)
        for record in records(batch, manifest["files"]):
            print(json.dumps(record, default=str, allow_nan=False), file=handle)
        handle.flush()
        os.fsync(handle.fileno())
        try:
            os.link(handle.name, dest)
        except FileExistsError:
            return verify_existing()
        sync_directory(output)
    return "saved"


def handle(body, message_id, staging, output):
    output.mkdir(parents=True, exist_ok=True)
    try:
        return process(body, message_id, staging, output)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError,
            zipfile.BadZipFile, RuntimeError, csv.Error, yaml.YAMLError, zlib.error) as exc:
        # Retain the original delivery for inspection/replay. Never log its contents.
        report = dict(message_id=message_id, body_base64=base64.b64encode(body).decode(),
                      error=str(exc) if isinstance(exc, InvalidBatch) else type(exc).__name__)
        marker(output / f"failed-{digest(body)}.json", report)
        return "quarantined"


def consume(connection, queue, staging, output, stop=None):
    channel = connection.channel()
    channel.queue_declare(queue=queue, durable=True)
    channel.basic_qos(prefetch_count=1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        def receive(ch, method, properties, body):
            started = time.monotonic()
            task = pool.submit(handle, body, properties.message_id, staging, output)
            # Service AMQP heartbeats even while transforming a large archive.
            while not wait([task], timeout=1).done:
                connection.sleep(0.001)
            try:
                result = task.result()
            except Exception:
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
                raise
            ch.basic_ack(delivery_tag=method.delivery_tag)
            print(json.dumps(dict(outcome=result, delivery_sha256=digest(body),
                                  redelivered=bool(method.redelivered),
                                  elapsed_ms=round((time.monotonic() - started) * 1000))),
                  flush=True)

        tag = channel.basic_consume(queue=queue, on_message_callback=receive, auto_ack=False)
        if stop is None:
            channel.start_consuming()
            return
        # Poll only to notice shutdown. Pika still pushes deliveries immediately.
        while not stop.is_set():
            connection.process_data_events(time_limit=1)
            if tag not in channel.consumer_tags:
                raise pika.exceptions.AMQPConnectionError("consumer cancelled")
        channel.basic_cancel(tag)


def supervise(params, queue, staging, output, stop):
    backoff = 1
    while not stop.is_set():
        started = time.monotonic()
        try:
            connection = pika.BlockingConnection(params)
            try:
                consume(connection, queue, staging, output, stop)
            finally:
                if connection.is_open:
                    connection.close()
        except (pika.exceptions.AMQPError, OSError) as exc:
            if time.monotonic() - started >= 60:
                backoff = 1
            delay = random.uniform(backoff / 2, backoff)
            print(json.dumps(dict(outcome="retry", error=type(exc).__name__,
                                  delay_seconds=round(delay, 2))), flush=True)
            stop.wait(delay)
            backoff = min(backoff * 2, 30)


def main():
    params = pika.URLParameters(os.environ["AMQP_URL"])
    params.heartbeat = 30
    params.socket_timeout = 5
    params.stack_timeout = 15
    params.blocked_connection_timeout = 30
    queue = os.getenv("ATLAS_QUEUE", "atlas.batches")
    if not queue:
        raise ValueError("empty queue name")
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    supervise(params, queue, DATA / "staging", DATA / "normalized" / "batches", stop)


if __name__ == "__main__":
    main()
