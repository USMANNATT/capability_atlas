import json
from unittest.mock import MagicMock

import pytest
import requests

from atlas.ingestion import ingest

RAW = b"\xef\xbb\xbfraw,\xff\x00\r\nraw,\xff\x00\r\n"
ZIP = b"PK\x03\x04\x00\xffuntouched"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    staging = tmp_path / "staging"
    inbox = tmp_path / "inbox"
    monkeypatch.setenv("AMQP_URL", "amqp://atlas:test@rabbitmq:5672/%2F")
    monkeypatch.setenv("ATLAS_QUEUE", "test.batches")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    broker = MagicMock()
    monkeypatch.setattr(ingest.pika, "BlockingConnection", broker)
    channel = broker.return_value.channel.return_value

    def get(url, **kwargs):
        assert kwargs["timeout"] == (5, 60)
        assert kwargs["stream"] and not kwargs["allow_redirects"]
        assert ("Authorization" in kwargs["headers"]) == url.startswith(ingest.GITHUB + "/")
        response = MagicMock(status_code=200, headers={})
        response.__enter__.return_value = response
        body = ZIP if url.endswith(".zip") else RAW
        if url.endswith("topstories.json"):
            body = b" [7, 8, 9, 10]\n"
        response.raw.read.return_value = body
        return response

    http = MagicMock(side_effect=get)
    monkeypatch.setattr(ingest.requests, "get", http)
    return staging, inbox, channel, http


def test_batch(setup):
    staging, inbox, channel, http = setup
    inbox.mkdir()
    (inbox / "new.CSV").write_bytes(RAW)
    (inbox / "ignore.txt").write_bytes(RAW)

    def check_staged(**message):
        event = json.loads(message["body"])
        path = staging / event["manifest"]
        manifest = json.loads(path.read_bytes())
        assert manifest["batch_id"] == event["batch_id"] == message["properties"].message_id
        assert len(manifest["files"]) == 16
        assert manifest["files"][-1]["inbox_name"] == "new.CSV"
        for entry in manifest["files"]:
            body = (path.parent / entry["path"]).read_bytes()
            expected = {"benchmark_data.zip": ZIP, "topstories.json": b" [7, 8, 9, 10]\n"}
            assert body == expected.get(entry["path"], RAW)
            assert entry["checksum"] == ingest.digest(body)
            assert entry["bytes"] == len(body)
        assert message["mandatory"] and message["properties"].delivery_mode == 2
        assert message["routing_key"] == "test.batches"

    channel.basic_publish.side_effect = check_staged
    ingest.run(staging, inbox)
    assert http.call_count == 15
    assert [c.args[0].split("/")[-1] for c in http.call_args_list[2:5]] == [
        "7.json", "8.json", "9.json"]
    channel.queue_declare.assert_called_once_with(queue="test.batches", durable=True)
    channel.confirm_delivery.assert_called_once_with()
    channel.basic_publish.assert_called_once()
    assert len(list(staging.glob("*/confirmed.json"))) == 1
    assert (inbox / "new.CSV").read_bytes() == RAW


def test_first_run_without_inbox(setup):
    staging, inbox, channel, _ = setup
    assert not inbox.exists()
    ingest.run(staging, inbox)
    assert inbox.is_dir()
    channel.basic_publish.assert_called_once()


def test_file_tracking(setup):
    staging, inbox, channel, _ = setup
    inbox.mkdir()
    for name, body, expected in [
        ("a.csv", RAW, ["a.csv"]), ("a.csv", RAW, []),
        ("b.csv", RAW, ["b.csv"]), ("a.csv", RAW + b"!", ["a.csv"]),
    ]:
        (inbox / name).write_bytes(body)
        ingest.run(staging, inbox)
        if not expected:
            assert channel.basic_publish.call_count == 1
            continue
        event = json.loads(channel.basic_publish.call_args.kwargs["body"])
        files = json.loads((staging / event["manifest"]).read_bytes())["files"]
        assert [f["inbox_name"] for f in files if "inbox_name" in f] == expected


def test_http_error_retained_without_publication(setup):
    staging, inbox, channel, http = setup
    response = http.side_effect(ingest.SOURCES["algolia.json"], timeout=(5, 60),
                                stream=True, allow_redirects=False, headers={})
    response.status_code = 429
    http.side_effect = [response]
    with pytest.raises(RuntimeError, match="429"):
        ingest.run(staging, inbox)
    assert next(staging.glob("*/algolia.json")).read_bytes() == RAW
    assert not list(staging.glob("*/manifest.json"))
    channel.basic_publish.assert_not_called()


def test_timeout(setup):
    staging, inbox, channel, http = setup
    http.side_effect = requests.Timeout
    with pytest.raises(requests.Timeout):
        ingest.run(staging, inbox)
    channel.basic_publish.assert_not_called()


def test_lost_confirmation_reuses_batch(setup):
    staging, inbox, channel, http = setup
    channel.basic_publish.side_effect = [ConnectionError("lost confirm"), None]
    with pytest.raises(ConnectionError):
        ingest.run(staging, inbox)
    assert not list(staging.glob("*/confirmed.json"))
    http.reset_mock()
    ingest.run(staging, inbox)
    http.assert_not_called()
    first, retry = channel.basic_publish.call_args_list
    assert first.kwargs["body"] == retry.kwargs["body"]
    assert first.kwargs["properties"].message_id == retry.kwargs["properties"].message_id
    assert len(list(staging.glob("*/confirmed.json"))) == 1
