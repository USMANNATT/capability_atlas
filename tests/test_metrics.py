from urllib.request import urlopen
from unittest.mock import patch
from prometheus_client import start_http_server
from atlas import metrics


def test_worker_metrics(monkeypatch):
    monkeypatch.setenv("AI_API_KEY","never-display-this")
    w = metrics.Worker("worker-3")
    with w.duration.time():
        for outcome in ("done","duplicate","retry","dead"):
            w.result(outcome,7)
    server, thread = start_http_server(0,addr="127.0.0.1",registry=w.registry)
    try:
        body = urlopen(f"http://127.0.0.1:{server.server_port}/metrics").read().decode()
        for name, count in dict(batches_processed_total=1,batches_failed_total=2,
                batches_retried_total=1,batches_dead_lettered_total=1,rows_written_total=7,
                duplicate_deliveries_total=1,batch_processing_seconds_count=1,worker_busy=0).items():
            assert f'{name}{{worker="worker-3"}} {count}.0' in body
        assert "never-display-this" not in body
    finally:
        server.shutdown()
        server.server_close()


def test_failed_job_preserves_success():
    with patch.object(metrics,"push") as send:
        metrics.finish("ingestion",True,1)
        assert "ingestion_last_success_timestamp_seconds" in send.call_args.args[1]
        metrics.finish("ingestion",False,2)
        assert "ingestion_last_success_timestamp_seconds" not in send.call_args.args[1]
        assert send.call_args.args[1]["ingestion_last_run_success"] == 0


def test_compose_forward_lookup(monkeypatch):
    monkeypatch.setenv("ATLAS_PROJECT","example")
    addresses = {"self":"10.0.0.5","example-worker-1":"10.0.0.3","example-worker-2":"10.0.0.5"}
    monkeypatch.setattr(metrics.socket,"gethostname",lambda: "self")
    monkeypatch.setattr(metrics.socket,"gethostbyname",addresses.__getitem__)
    assert metrics.replica() == "worker-2"


def test_partly_failed_source():
    import pytest
    job = metrics.Ingestion()
    with pytest.raises(TimeoutError), job.fetch("algolia"):
        raise TimeoutError
    with job.fetch("algolia") as group:
        group["bytes_fetched"] += 15
    with patch.object(metrics,"push") as push:
        job.report(False,3)
    source = push.call_args_list[0].args[1]
    assert source["bytes_fetched"] == 15 and source["fetch_success"] == 0
    assert "fetch_last_success_timestamp_seconds" not in source


def test_push_failure_does_not_leak(monkeypatch,capsys):
    monkeypatch.setenv("PUSHGATEWAY_URL","http://secret.invalid")
    with patch.object(metrics,"pushadd_to_gateway",side_effect=OSError("secret")):
        metrics.finish("aggregation",True,1)
    assert "secret" not in capsys.readouterr().out
