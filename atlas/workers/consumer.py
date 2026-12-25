"""Production PostgreSQL worker. All AMQP operations stay on the connection thread."""
from concurrent.futures import ThreadPoolExecutor, wait
import json
import os
import random
import signal
import socket
from threading import Event
import time

from atlas import metrics
import pika
import psycopg

from atlas.workers.clean import LIMIT
from atlas.common import DATA
from atlas.workers.store import envelope, migrate, process

WORKER = os.getenv("WORKER_ID") or socket.gethostname()


def log(event, **fields):
    print(json.dumps(dict(event=event, worker_id=WORKER, **fields)), flush=True)


def execute(key, staging, stop):
    delay = 1
    while not stop.is_set():
        try:
            with psycopg.connect(os.getenv("DATABASE_URL", ""), autocommit=True,
                                 connect_timeout=LIMIT["connect_timeout"]) as db:
                migrate(db)
                return process(db, key, staging)
        except psycopg.Error as exc:
            metrics.worker.db_errors.inc()
            log("database_retry", batch_id=key, error=type(exc).__name__, delay=delay)
            stop.wait(delay)
            delay = min(delay * 2, LIMIT["retry_cap"])
    return "retry", 0, 0


def settle(channel, queue, method, props, body, outcome):
    if outcome in ("done", "duplicate"):
        channel.basic_ack(delivery_tag=method.delivery_tag)
    elif outcome == "dead":
        # Existing ingestor declares a plain durable queue. Adding x-arguments
        # to it in place would cause PRECONDITION_FAILED.
        channel.basic_publish(exchange="", routing_key=queue + ".dead", mandatory=True,
                              properties=pika.BasicProperties(delivery_mode=2,
                                  message_id=props.message_id, content_type="application/json"),
                              body=body)
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
    else:
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)


def consume(conn, queue, staging, stop):
    ch = conn.channel()
    for name in (queue, queue + ".dead"):
        ch.queue_declare(queue=name, durable=True)
    ch.confirm_delivery()
    ch.basic_qos(prefetch_count=1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        def receive(*args):
            with metrics.worker.busy.track_inprogress(), metrics.worker.duration.time():
                handle(*args)

        def handle(channel, method, props, body):
            start = time.monotonic()
            try:
                key = envelope(body, props.message_id)
            except (ValueError, KeyError, TypeError, RecursionError):
                key = None
                outcome, seen, stored = "dead", 0, 0
            else:
                task = pool.submit(execute, key, staging, stop)
                while not wait([task], timeout=1).done:
                    conn.sleep(0.001)
                outcome, seen, stored = task.result()
            settle(channel, queue, method, props, body, outcome)
            metrics.worker.result(outcome, stored)
            log(outcome, batch_id=key, records_seen=seen, records_stored=stored,
                records_skipped=seen-stored, duration_ms=round((time.monotonic()-start)*1000))

        tag = ch.basic_consume(queue=queue, on_message_callback=receive, auto_ack=False)
        while not stop.is_set():
            conn.process_data_events(time_limit=1)
            if tag not in ch.consumer_tags:
                raise pika.exceptions.AMQPConnectionError("consumer cancelled")
        ch.basic_cancel(tag)


def main():
    metrics.worker = metrics.Worker(metrics.replica())
    metrics.serve(metrics.worker.registry)
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    params = pika.URLParameters(os.environ["AMQP_URL"])
    params.heartbeat = LIMIT["heartbeat"]
    params.blocked_connection_timeout = LIMIT["heartbeat"]
    queue = os.getenv("ATLAS_QUEUE", "atlas.batches")
    if not queue:
        raise ValueError("missing queue")
    delay = 1
    while not stop.is_set():
        try:
            with pika.BlockingConnection(params) as conn:
                delay = 1
                consume(conn, queue, DATA / "staging", stop)
        except (pika.exceptions.AMQPError, OSError) as exc:
            log("broker_retry", error=type(exc).__name__)
            stop.wait(random.uniform(delay/2, delay))
            delay = min(2*delay, LIMIT["retry_cap"])


if __name__ == "__main__":
    main()
