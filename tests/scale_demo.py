"""Run only through scripts/test_scale.sh in a private loopback network."""
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import time
from contextlib import redirect_stdout

import pika

import psycopg

from atlas.workers import consumer, store
from test_clean import create_batch


def replica(queue, root, stop, crash):
    if crash:
        # Kill the process at the most dangerous point: committed, still unacked.
        from pika.adapters.blocking_connection import BlockingChannel
        BlockingChannel.basic_ack = lambda *a, **kw: os._exit(71)
    with open(os.devnull, "w") as sink, redirect_stdout(sink):
        with pika.BlockingConnection() as conn:
            consumer.consume(conn, queue, root, stop)


def wait_for(condition, timeout=60):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise TimeoutError("isolated worker check timed out")
        time.sleep(0.025)


def run(db, channel, root, count, crash=False):
    ctx = mp.get_context("spawn")
    queue = channel.queue_declare(queue="synthetic." + root.name, durable=True).method.queue
    root.mkdir()
    keys = [f"{root.name}-{i}".encode().hex().zfill(32) for i in range(1 if crash else 50)]
    batches = [(create_batch(root, key), key) for key in keys]

    def done():
        return db.execute("SELECT count(*) FROM batches WHERE batch_id=ANY(%s) AND status='done'",
                          (keys,)).fetchone()[0] == len(keys)

    stop = ctx.Event()
    children = []

    def start(fault=False):
        proc = ctx.Process(target=replica, args=(queue, root, stop, fault), daemon=True)
        proc.start()
        children.append(proc)
        return proc

    def state():
        return channel.queue_declare(queue=queue, passive=True).method

    try:
        for _ in range(count):
            start(crash)
        wait_for(lambda: state().consumer_count == count)
        started = time.monotonic()
        for body, key in batches:
            channel.basic_publish("", queue, body, pika.BasicProperties(message_id=key), mandatory=True)
        if crash:
            children[0].join(15)
            assert children[0].exitcode == 71
            assert done()
            wait_for(lambda: state().message_count == 1)
            start()
            wait_for(lambda: state().consumer_count == 1 and state().message_count == 0)
        wait_for(done)
        elapsed = time.monotonic() - started
    finally:
        stop.set()
        for child in children:
            child.join(10)
            if child.is_alive():
                child.kill()
                child.join()
    assert all(p.exitcode == 0 for p in children[int(crash):])
    assert state().consumer_count == state().message_count == 0
    assert db.execute("SELECT count(*) FROM batch_files WHERE batch_id=ANY(%s)",
                      (keys,)).fetchone()[0] == 8 * len(keys)
    if crash:
        assert db.execute("SELECT attempts FROM batches WHERE batch_id=%s", (keys[0],)).fetchone() == (1,)
        print("PASS crash before ack: requeued, replayed, original output preserved")
    else:
        print(f"PASS {count} worker(s): 50 batches in {elapsed:.3f}s ({50/elapsed:.1f} batches/s)")


if __name__ == "__main__":
    if os.getenv("AMQP_URL") or os.getenv("ATLAS_ISOLATED_TEST") != "1":
        raise SystemExit("Use the disposable broker test wrapper")
    with (tempfile.TemporaryDirectory() as directory, pika.BlockingConnection() as conn,
          psycopg.connect(autocommit=True) as db):
        store.migrate(db)
        channel = conn.channel()
        channel.confirm_delivery()
        for n in (1, 4):
            run(db, channel, Path(directory) / str(n), n)
        run(db, channel, Path(directory) / "crash", 1, True)
