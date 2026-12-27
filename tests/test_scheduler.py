import gzip
import json
import os
from unittest.mock import MagicMock

import pytest

from atlas.ingestion import ingest, scheduler
from atlas.workers import clean


@pytest.mark.parametrize("source",scheduler.DEMO)
def test_records_without_capability_claims(source):
    name = next(iter(scheduler.urls(source)))
    meta = dict(path=name,fetched_at="2026-01-01")
    body = scheduler.fixture(source,1)
    rows, errors, seen = clean.clean_batch([(clean.source_for(name),meta,gzip.compress(body))])
    assert seen == 1 and not errors
    record, assessment = next(iter(rows.values()))
    assert assessment is None and record["evidence_status"]=="unreviewed"
    assert record["source_tier"]==scheduler.CONFIG[source]["tier"]
    if source=="huggingface":
        assert record["details"]==dict(downloads=20,likes=1,license="mit",trending_score=1)
    elif source=="stackexchange":
        assert record["details"]["views"]==1 and record["details"]["topics"]==["ai"]
    else:
        assert record["details"]["authors"]==["Test author"]
        assert record["source_id"]=="demo-1" and record["clean_text"]


def test_retry_then_repeat(tmp_path,monkeypatch):
    monkeypatch.setenv("ATLAS_INGEST_DEMO","1")
    publish = MagicMock(side_effect=[ConnectionError(),None,None])
    monkeypatch.setattr(ingest,"publish",publish)
    for _ in range(4):
        scheduler.once("huggingface",tmp_path,tmp_path,True)
    assert publish.call_count==3
    assert publish.call_args_list[0]==publish.call_args_list[1]
    assert len(list(tmp_path.glob("*/confirmed.json")))==2
    state = json.loads((tmp_path/".schedule/huggingface.json").read_bytes())
    assert state["runs_failed"]==1 and state["unchanged"]==1
    repeat, = tmp_path.glob("*/unchanged.json")
    os.utime(repeat,(0,0))
    scheduler.expire(tmp_path,1)
    assert not repeat.exists()
    assert len(list(tmp_path.glob("*/manifest.json")))==2


def test_lock_and_empty_csv(tmp_path,monkeypatch):
    monkeypatch.setattr(ingest,"publish",MagicMock())
    inbox = tmp_path/"inbox"
    scheduler.once("inbox",tmp_path,inbox)
    with scheduler.lock(tmp_path/".schedule/inbox.lock"),pytest.raises(BlockingIOError):
        scheduler.once("inbox",tmp_path,inbox)
    (inbox/"a.csv").write_bytes(b"raw\r\n")
    for _ in range(2):
        scheduler.once("inbox",tmp_path,inbox)
    ingest.publish.assert_called_once()


def test_quota_and_secrets(tmp_path,monkeypatch):
    monkeypatch.setenv("STACK_EXCHANGE_KEY","private-key")
    response = MagicMock(headers={},status_code=200)
    response.__enter__.return_value=response
    body = gzip.compress(b'{"backoff":180,"quota_remaining":0,"items":[]}')
    response.raw.read.return_value=body
    request = MagicMock(return_value=response)
    monkeypatch.setattr(ingest.requests,"get",request)
    monkeypatch.setattr(ingest,"publish",MagicMock())
    for _ in range(2):
        scheduler.once("stackexchange",tmp_path,tmp_path,True)
    assert request.call_count==1 and request.call_args.kwargs["params"]["key"]=="private-key"
    assert next(tmp_path.glob("[0-9a-f]*/stackexchange.json")).read_bytes()==body
    assert "private-key" not in next(tmp_path.glob("*/manifest.json")).read_text()
    state=json.loads((tmp_path/".schedule/stackexchange.json").read_bytes())
    assert state["due"]-state["checked"]>86000


def test_bad_questions_are_skipped():
    body=json.loads(scheduler.fixture("stackexchange",1))
    body["items"].append({"question_id":"invalid"})
    rows,errors,n=clean.clean_batch([("stackexchange",dict(path="stackexchange.json",
        fetched_at="2026-01-01"),json.dumps(body).encode())])
    assert n==2 and len(rows)==len(errors)==1


def test_demo_disables_external_sources(tmp_path,monkeypatch):
    monkeypatch.setenv("ATLAS_INGEST_DEMO","1")
    assert scheduler.once("epoch",tmp_path,tmp_path,True) is None
    assert json.loads((tmp_path/".schedule/epoch.json").read_text())["status"]=="disabled"


def test_source_failure_is_isolated_and_retry_backoff(tmp_path,monkeypatch):
    monkeypatch.setenv("ATLAS_INGEST_DEMO","1")
    monkeypatch.setenv("ATLAS_DEMO_FAIL","stackexchange")
    monkeypatch.setattr(ingest,"publish",MagicMock())
    for delay in (10,20,40):
        due=scheduler.once("stackexchange",tmp_path,tmp_path,True)
        state=json.loads((tmp_path/".schedule/stackexchange.json").read_text())
        assert abs(due-state["checked"]-delay)<1
    scheduler.once("arxiv",tmp_path,tmp_path,True)
    ingest.publish.assert_called_once()


def test_search_envelope_metadata_is_not_a_change():
    response = MagicMock(headers={})
    assert scheduler.observe("hn",{},response,b'{"hits":[],"processingTimeMS":1}',"algolia.json")==scheduler.observe(
        "hn",{},response,b'{"hits":[],"processingTimeMS":2}',"algolia.json")
