from concurrent.futures import ThreadPoolExecutor
import io
import json
from unittest.mock import MagicMock
import zipfile

import pytest

from atlas.ingestion import ingest
from atlas.offline import worker


@pytest.fixture
def sample(tmp_path):
    return synthetic_batch(tmp_path)


def synthetic_batch(tmp_path, key="a" * 32):
    staging = tmp_path / "staging"
    output = tmp_path / "output"
    batch = staging / key
    batch.mkdir(parents=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("../scores.csv", "model,score\nA,42\n")
    bodies = {
        "algolia.json": b'{"hits":[{"objectID":"7","title":"<b>Story</b>"}]}',
        "topstories.json": b'[7]',
        "story-0.json": b'{"id":7,"title":"Story"}',
        "repositories.json": b'{"items":[{"id":7,"full_name":"org/repo","html_url":"https://github.com/org/repo"}]}',
        "verified.json": b'[{"name":"entry"}]',
        "polyglot_leaderboard.yml": b'- model: A\n  score: 42',
        "benchmark_data.zip": buf.getvalue(),
        "inbox-7.csv": b'\xef\xbb\xbf id ,text\r\n1,"a,b"\r\n',
    }
    files = [ingest.save(batch / name, body) for name, body in bodies.items()]
    files[-1]["inbox_name"] = "sample.csv"
    ingest.marker(batch / "manifest.json", dict(batch_id=key, files=files))
    body = json.dumps(dict(batch_id=key, manifest=f"{key}/manifest.json")).encode()
    return body, key, staging, output


def test_sources_and_concurrent_replay(sample):
    body, key, staging, output = sample
    batch = staging / key
    original = {p: p.read_bytes() for p in batch.iterdir()}
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: worker.handle(*sample), range(2))) == ["replayed", "saved"]
    result, = output.iterdir()
    before = result.stat().st_ino
    assert worker.handle(*sample) == "replayed"
    assert result.stat().st_ino == before
    header, *rows = map(json.loads, result.read_bytes().splitlines())
    assert header["batch_id"] == key
    assert [r["kind"] for r in rows] == [
        "evidence", "ranking", "evidence", "swebench", "aider", "epoch", "inbox"]
    assert rows[0]["record"]["title"] == "Story"
    assert rows[2]["record"]["source"] == "github"
    assert rows[-2]["record"]["fields"]["score"] == "42"
    assert rows[-1]["record"]["fields"] == {"id": "1", "text": "a,b"}
    assert not (output.parent / "scores.csv").exists()
    assert {p: p.read_bytes() for p in batch.iterdir()} == original


def delivery(sample):
    body, key, staging, output = sample
    connection = MagicMock()
    channel = connection.channel.return_value
    def run():
        callback = channel.basic_consume.call_args.kwargs["on_message_callback"]
        callback(channel, MagicMock(delivery_tag=3), MagicMock(message_id=key), body)
    channel.start_consuming.side_effect = run
    return connection, channel


def test_ack_after_output(sample):
    _, key, staging, output = sample
    conn, ch = delivery(sample)
    def check(**kwargs):
        assert (output / f"{key}.jsonl").is_file()
    ch.basic_ack.side_effect = check
    worker.consume(conn, "synthetic", staging, output)
    ch.queue_declare.assert_called_once_with(queue="synthetic", durable=True)
    ch.basic_qos.assert_called_once_with(prefetch_count=1)
    assert ch.basic_consume.call_args.kwargs["auto_ack"] is False
    ch.basic_ack.assert_called_once_with(delivery_tag=3)


@pytest.mark.parametrize("error", ["checksum", "traversal", "symlink", "bad_json", "wrong_id", "bad_zip"])
def test_quarantine(sample, error):
    body, key, staging, output = sample
    batch = staging / key
    if error == "checksum":
        (batch / "story-0.json").write_bytes(b"bad")
    elif error == "traversal":
        body = body.replace(b"manifest.json", b"../secret")
    elif error == "symlink":
        (batch / "story-0.json").rename(batch / "other")
        (batch / "story-0.json").symlink_to(batch / "other")
    elif error == "bad_json":
        body = b"{"
    elif error == "wrong_id":
        key = "b" * 32
    else:
        manifest = batch / "manifest.json"
        data = json.loads(manifest.read_bytes())
        (batch / "benchmark_data.zip").write_bytes(b"bad")
        data["files"][-2].update(bytes=3, checksum=ingest.digest(b"bad"))
        ingest.marker(manifest, data)
    conn, ch = delivery((body, key, staging, output))
    worker.consume(conn, "synthetic", staging, output)
    report, = output.iterdir()
    assert report.name.startswith("failed-")
    ch.basic_ack.assert_called_once_with(delivery_tag=3)


def test_io_failure_requeues(sample, monkeypatch):
    _, _, staging, output = sample
    conn, ch = delivery(sample)
    monkeypatch.setattr(worker.os, "link", MagicMock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        worker.consume(conn, "synthetic", staging, output)
    ch.basic_nack.assert_called_once_with(delivery_tag=3, requeue=True)
    ch.basic_ack.assert_not_called()
    assert not list(output.iterdir())


def test_quarantine_write_failure_requeues(sample, monkeypatch):
    _, key, staging, output = sample
    conn, ch = delivery((b"bad", key, staging, output))
    monkeypatch.setattr(worker, "marker", MagicMock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        worker.consume(conn, "synthetic", staging, output)
    ch.basic_nack.assert_called_once_with(delivery_tag=3, requeue=True)
    ch.basic_ack.assert_not_called()


def test_missing_mount_requeues(sample):
    _, _, staging, output = sample
    conn, ch = delivery(sample)
    with pytest.raises(FileNotFoundError):
        worker.consume(conn, "synthetic", staging / "unmounted", output)
    ch.basic_nack.assert_called_once_with(delivery_tag=3, requeue=True)
    ch.basic_ack.assert_not_called()


def test_missing_file_bounded_with_staging_present(sample, monkeypatch):
    body, key, staging, output = sample
    (staging / ".lock").touch()
    (staging / key / "algolia.json").rename(staging / key / "unavailable")
    sleeps = []
    monkeypatch.setattr(worker.time, "sleep", sleeps.append)
    assert worker.handle(*sample) == "quarantined"
    assert sleeps == [1, 2, 4]
    report, = output.iterdir()
    assert "missing staged file" in json.loads(report.read_bytes())["error"]


def test_temporary_missing_file_restored(sample, monkeypatch):
    _, key, staging, _ = sample
    (staging / ".lock").touch()
    path = staging / key / "verified.json"
    moved = path.rename(path.with_suffix(".offline"))
    monkeypatch.setattr(worker.time, "sleep", lambda _: moved.rename(path))
    assert worker.handle(*sample) == "saved"


def test_lost_ack_replay(sample):
    _, key, staging, output = sample
    conn, ch = delivery(sample)
    ch.basic_ack.side_effect = worker.pika.exceptions.StreamLostError("disconnected")
    with pytest.raises(worker.pika.exceptions.StreamLostError):
        worker.consume(conn, "synthetic", staging, output)
    inode = (output / f"{key}.jsonl").stat().st_ino
    conn, ch = delivery(sample)
    worker.consume(conn, "synthetic", staging, output)
    ch.basic_ack.assert_called_once()
    assert (output / f"{key}.jsonl").stat().st_ino == inode


def test_reconnect_after_outage(sample, monkeypatch):
    _, _, staging, output = sample
    stop = worker.Event()
    waits = []
    monkeypatch.setattr(stop, "wait", waits.append)
    conn = MagicMock()
    conn.process_data_events.side_effect = lambda **kw: stop.set()
    ch = conn.channel.return_value
    ch.basic_consume.return_value = "consumer"
    ch.consumer_tags = ["consumer"]
    connect = MagicMock(side_effect=[worker.pika.exceptions.AMQPConnectionError()] * 8 + [conn])
    monkeypatch.setattr(worker.pika, "BlockingConnection", connect)
    worker.supervise(None, "synthetic", staging, output, stop)
    assert connect.call_count == 9
    assert all(cap / 2 <= wait <= cap for wait, cap in zip(waits, [1, 2, 4, 8, 16, 30, 30, 30]))
    assert len(waits) == 8
    ch.basic_cancel.assert_called_once_with("consumer")
    conn.close.assert_called_once()


def test_offline_recovery_after_quarantine(sample, monkeypatch):
    from atlas.offline.replay import replay

    _, key, staging, output = sample
    monkeypatch.setattr(worker.pika, "BlockingConnection", MagicMock(side_effect=AssertionError))
    payload = staging / key / "verified.json"
    original = payload.read_bytes()
    payload.write_bytes(b"damaged")
    assert worker.handle(*sample) == "quarantined"
    report, = output.iterdir()
    before = report.read_bytes()
    with pytest.raises(worker.InvalidBatch):
        replay(key, staging, output)
    with pytest.raises(ValueError):
        replay("../invalid", staging, output)
    payload.write_bytes(original)
    assert replay(key, staging, output) == "saved"
    assert replay(key, staging, output) == "replayed"
    assert report.read_bytes() == before
    worker.pika.BlockingConnection.assert_not_called()
