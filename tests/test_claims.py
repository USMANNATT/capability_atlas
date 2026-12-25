import asyncio
from datetime import datetime, timezone
import json
import os
import time
from unittest.mock import MagicMock

from aiohttp.test_utils import TestClient, TestServer
import psycopg
import pytest
import requests

from atlas.aggregation import claims, helpers
from atlas.dashboard import dashboard
from atlas.workers import store


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("AI_API_KEY", raising=False)
    monkeypatch.delenv("ATLAS_AI", raising=False)
    monkeypatch.delenv("PUSHGATEWAY_URL", raising=False)
    monkeypatch.setattr(requests, "post", MagicMock(side_effect=AssertionError("network forbidden")))


def point(i, value, tier="independent", benchmark="A", metric="accuracy"):
    return dict(record_id=i, assessment_id=i, source_tier=tier, score=value, source="lab",
                details={"benchmark":benchmark, "metric":metric}, autonomous_steps=None,
                total_steps=None, evaluation_date=datetime(2025,1,i,tzinfo=timezone.utc))


def test_metrics():
    rows = [point(1,10),point(2,25),point(3,15,"vendor"),point(4,80,benchmark="B"),
            point(5,30,"vendor",metric="precision")]
    facts = claims.facts_for("Claude","4",rows)
    a, other, b = facts["benchmarks"]
    assert a["independent_best"]["record_id"] == 2
    assert a["vendor_best"]["score"] == 15 and a["gap"] == -10
    assert a["independent_trend"]["change"] == 15 and a["vendor_trend"] is None
    assert a["independent_best"]["autonomy_pct"] is None
    assert other["gap"] is b["gap"] is None
    assert b["independent_best"]["score"] == 80 and b["benchmark"] == "B"
    assert facts["evidence_rows"] == 5 and facts["distinct_sources"] == 1


def test_rules_and_ai_validation():
    assert helpers.match("claude-sonnet-4") == helpers.match("Claude 4 Sonnet") == ("Claude","4 sonnet")
    assert helpers.match("openai/GPT-4o") == ("GPT","4o")
    assert helpers.match("Gemini2.5-Pro") == ("Gemini","2.5 pro")
    assert helpers.match("Qwen3-32B") == ("Qwen","3 32b")
    assert helpers.match("Kimi K2") == ("Kimi","2")
    assert helpers.match("Local 7") is None
    for family,version in [("Other","7"),("Claude","8"),("Claude","7.0")]:
        assert helpers.ai_match("Local 7",dict(input="Local 7",family=family,version=version)) is None


def test_domains_and_priority():
    def row(i, name, title, domain=None):
        return dict(record_id=i,model_version=name,title=title,domain=domain,details={},clean_text=None)
    data = [row(1,"Claude 4","Example","other"),row(2,"Mystery 3","Unclear"),
            row(3,"Local","Invalid"),row(4,"GPT 4","debugging")]
    ai = MagicMock()
    def classify(kind,inputs):
        if kind == "name":
            assert set(inputs) == {"Mystery 3","Local"}
            return {"Mystery 3":dict(input="Mystery 3",family="Claude",version="3")}
        assert inputs=={"Unclear","Invalid"}
        return {"Unclear":{"domain":"game_development"},"Invalid":{"domain":"unknown"}}
    ai.classify.side_effect=classify
    names,domains,stats=claims.classify(data,ai)
    assert domains=={1:("other","rule"),2:("game_development","ai"),4:("bug_fixing","rule")}
    assert names["Mystery 3"]==("Claude","3","ai")
    assert stats["domains"]==dict(rule=2,ai=1,unmatched=1)


def test_sentence_fallback_and_cache(monkeypatch):
    facts=claims.facts_for("Claude","4",[point(1,80),point(2,70)])
    db=MagicMock()
    db.execute.return_value.fetchone.return_value=None
    ai=helpers.Helper(db)
    assert ai.sentence(facts)[1]=="template"
    ai.key="mock"
    ai.ask=MagicMock(return_value="Claude 4 can beat benchmark X by 999 points.")
    assert ai.sentence(facts)[1]=="template"
    ai.ask.return_value=helpers.phrases(facts)[1]
    assert ai.sentence(facts)[1]=="ai"
    assert ai.ask.call_args.args[1] == facts
    db.execute.return_value.fetchone.return_value=(ai.ask.return_value,)
    ai.ask.reset_mock()
    assert ai.sentence(facts)[1]=="ai"
    ai.ask.assert_not_called()


def test_transport_failure(monkeypatch):
    ai=helpers.Helper(MagicMock())
    ai.key="mock"
    monkeypatch.setattr(helpers.time,"sleep",lambda _:None)
    requests.post.side_effect=requests.Timeout
    for _ in range(10):
        assert ai.ask("mock",{}) is None
    assert requests.post.call_count == len(helpers.AI["models"])*helpers.AI["breaker"]


@pytest.mark.skipif(os.getenv("ATLAS_ISOLATED_TEST")!="1",reason="disposable PostgreSQL only")
def test_database_and_websocket(monkeypatch):
    monkeypatch.setenv("PGOPTIONS","-c search_path=claims_test")
    # Keep all claim fixtures out of the worker suite's schema.
    with psycopg.connect(autocommit=True) as db:
        db.execute("CREATE SCHEMA claims_test")
        db.execute("SET search_path=claims_test")
        store.migrate(db)
        db.execute("INSERT INTO batches(batch_id,source,raw_path) VALUES('test','mixed','manifest')")
        def add(name,tier="independent",score=10):
            rid=db.execute("""INSERT INTO records(batch_id,source,source_id,source_tier,title,
              source_url,collected_at,raw_path,evidence_status,domain,details)
              VALUES('test','fixture',nextval('records_record_id_seq')::text,%s,%s,
              'https://example.org',now(),'x','unreviewed','bug_fixing',
              '{"benchmark":"A","metric":"accuracy","topics":["tools"]}') RETURNING record_id""",
              (tier,name)).fetchone()[0]
            if tier!="community":
                db.execute("""INSERT INTO assessments(record_id,batch_id,version,model_version,
                   evidence_status,source_tier,score,source_url,fingerprint)
                   VALUES(%s,'test',1,%s,'unreviewed',%s,%s,'https://example.org','x')""",
                   (rid,name,tier,score))
        for name in ["Claude 3","Claude 3","Claude 4","Claude 5","Qwen 2","Unlisted 6"]:
            add(name)
        add("Claude 4","vendor",40)
        def rebuild():
            return claims.rebuild(db,helpers.Helper(db),time.monotonic())
        def snapshot():
            return [db.execute("SELECT * FROM "+t+" ORDER BY 1,2").fetchall()
                    for t in ("claims","claim_evidence")]
        rebuild()
        original=snapshot()
        assert len(original[0])==2 and len(original[1])==3
        assert db.execute("SELECT model_version,status,text_source FROM claims WHERE family='Claude'").fetchone()==("4","ready","template")
        assert db.execute("SELECT status,claim_text FROM claims WHERE family='Qwen'").fetchone()==("insufficient_evidence",None)
        add("Claude 5","community",999)
        rebuild()
        assert original==snapshot()
        assert not db.execute("SELECT * FROM claims LEFT JOIN claim_evidence USING(claim_id) WHERE record_id IS NULL").fetchall()
        db.execute("UPDATE records SET source='hn' WHERE source_tier='community'")
        result=dashboard.snapshot(db)
        story, = result["community"]["bug_fixing"]
        assert story["title"] == "Claude 5" and story["source"] == "hn"
        assert result["community"]["math_reasoning"] == []
        topic, = result["trending"]
        assert (topic["topic"],topic["mentions"]) == ("tools",1)
        assert len(topic["evidence"]) == 1
        assert len(result["domains"]["bug_fixing"][0]["alternatives"])==3
        fake=helpers.Helper(db)
        fake.key="mock"
        fake.ask=MagicMock(return_value=None)
        claims.rebuild(db,fake,time.monotonic())
        assert original==snapshot()
        async def websocket():
            async with TestClient(TestServer(dashboard.app())) as client:
                ws=await client.ws_connect("/ws")
                assert await ws.receive_str(timeout=4)=="refresh"
                rebuild()
                assert await ws.receive_str(timeout=4)=="refresh"
                res=await client.get("/api/claims")
                assert res.status == 200
                payload = await res.json()
                assert len(payload["domains"]["bug_fixing"][0]["evidence"]) == 2
                assert payload["community"]["bug_fixing"][0]["title"] == "Claude 5"
                page = await client.get("/")
                assert page.status == 200 and 'id="feeds"' in await page.text()
                assert (await client.get("/assets/cards.js")).status == 200
                await ws.close()
        asyncio.run(websocket())
