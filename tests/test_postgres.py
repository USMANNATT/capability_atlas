"""Only enabled in scripts/test_postgres.sh's disposable loopback namespace."""
import multiprocessing as mp
import os
import time

import pika
import psycopg
import pytest

from atlas.workers import consumer, store
from test_clean import create_batch

pytestmark = pytest.mark.skipif(os.getenv("ATLAS_ISOLATED_TEST") != "1",
                                reason="requires disposable databases")
QUEUE = "synthetic.postgres"


def wait_until(check):
    end = time.monotonic() + 35
    while not check():
        if time.monotonic() > end:
            raise TimeoutError("worker timed out")
        time.sleep(.05)


def replica(folder, stop, crash):
    if crash:
        from pika.adapters.blocking_connection import BlockingChannel
        BlockingChannel.basic_ack = lambda *args, **kw: os._exit(71)
    with pika.BlockingConnection() as connection:
        consumer.consume(connection, QUEUE, folder, stop)


def snapshot(db):
    return [db.execute(f"SELECT * FROM {name} ORDER BY 1,2").fetchall()
            for name in ("batches", "batch_files", "records", "assessments",
                         "processing_errors", "topic_mentions")]


def test_commit_redelivery_versions_and_dlq(tmp_path):
    ctx = mp.get_context("spawn")
    key = "a"*32
    original = create_batch(tmp_path, key)
    with psycopg.connect(autocommit=True) as db, pika.BlockingConnection() as conn:
        store.migrate(db)
        ch = conn.channel()
        ch.queue_declare(queue=QUEUE, durable=True)
        ch.confirm_delivery()

        def send(body, batch):
            ch.basic_publish("", QUEUE, body,
                             pika.BasicProperties(message_id=batch, delivery_mode=2), mandatory=True)

        def state(queue=QUEUE):
            return ch.queue_declare(queue=queue, passive=True).method

        def run(n, condition, crash=False):
            stop = ctx.Event()
            children = [ctx.Process(target=replica, args=(tmp_path,stop,crash), daemon=True)
                        for _ in range(n)]
            for child in children:
                child.start()
            try:
                if crash:
                    children[0].join(30)
                    assert children[0].exitcode == 71
                else:
                    wait_until(lambda: state().consumer_count == n and condition())
            finally:
                stop.set()
                for child in children:
                    child.join(8)
                    if child.is_alive():
                        child.kill()
                        child.join()
            if not crash:
                assert all(p.exitcode == 0 for p in children)
                assert state().message_count == 0

        send(original, key)
        run(1, None, True)
        wait_until(lambda: state().message_count == 1)
        first = snapshot(db)
        assert db.execute("SELECT status, attempts FROM batches").fetchone() == ("done",1)
        assert len(first[2]) == 10 and len(first[3]) == 7 and len(first[4]) == 6
        assert not first[-1]
        assert db.execute("SELECT count(*) FROM assessments WHERE source_tier='community'").fetchone()[0] == 0

        send(original, key)
        run(4, lambda: state().message_count == 0)
        assert snapshot(db) == first
        assert consumer.execute(key, tmp_path, ctx.Event())[0] == "duplicate"
        assert snapshot(db) == first
        for letter, rate, expected in [("b",75,7), ("c",80,8)]:
            new = letter*32
            send(create_batch(tmp_path,new,rate), new)
            run(1, lambda: db.execute("SELECT status FROM batches WHERE batch_id=%s",
                                     (new,)).fetchone() == ("done",))
            assert db.execute("SELECT count(*) FROM assessments").fetchone()[0] == expected
        assert db.execute("SELECT count(*) FROM records").fetchone()[0] == 10
        before = snapshot(db)
        broken = "d"*32
        body = create_batch(tmp_path, broken)
        (tmp_path/broken/"verified.json").write_bytes(b"bad")
        send(body, broken)
        run(1, lambda: state(QUEUE+".dead").message_count == 1)
        assert db.execute("SELECT status,attempts FROM batches WHERE batch_id=%s",
                          (broken,)).fetchone() == ("failed",3)
        assert db.execute("SELECT count(*) FROM processing_errors WHERE stage='verify'").fetchone()[0] == 3
        assert snapshot(db)[1:4] == before[1:4]
        assert ch.basic_get(QUEUE+".dead", auto_ack=False)[2] == body


def test_transaction_rollback(tmp_path):
    key = "f"*32
    create_batch(tmp_path, key)
    with psycopg.connect(autocommit=True) as db:
        store.migrate(db)
        db.execute("""ALTER TABLE records ADD CONSTRAINT test_fault CHECK
                       (batch_id <> 'ffffffffffffffffffffffffffffffff' OR source <> 'inbox')""")
        before = snapshot(db)
        assert store.process(db, key, tmp_path)[0] == "retry"
        assert snapshot(db)[1:4] == before[1:4]
        assert db.execute("SELECT stage FROM processing_errors WHERE batch_id=%s", (key,)).fetchone() == ("store",)


def test_scheduled_repeat_preserves_existing_record(tmp_path):
    from atlas.ingestion.ingest import save, marker
    from atlas.ingestion.scheduler import fixture
    with psycopg.connect(autocommit=True) as db:
        store.migrate(db)
        for letter in "89":
            key = letter*32
            folder = tmp_path/key
            folder.mkdir()
            meta = save(folder/"huggingface.json",fixture("huggingface",1))
            marker(folder/"manifest.json",dict(batch_id=key,files=[meta],source="huggingface",
                                             staged_at=meta["fetched_at"]))
            assert store.process(db,key,tmp_path)[0]=="done"
        assert db.execute("SELECT batch_id FROM records WHERE source='huggingface'").fetchall()==[("8"*32,)]
        assert db.execute("SELECT inserted,updated,skipped FROM batch_counts WHERE batch_id=%s",
                          ("9"*32,)).fetchone()==(0,0,1)
        assert not db.execute("SELECT 1 FROM assessments JOIN records USING(record_id) WHERE source='huggingface'").fetchall()
