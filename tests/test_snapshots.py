from datetime import datetime, timezone
from unittest.mock import MagicMock
import os
import asyncio
import psycopg
import pytest
from aiohttp.test_utils import TestClient, TestServer

from atlas.aggregation import snapshots as s, helpers, claims
from atlas.dashboard.dashboard import app
from atlas.workers.store import migrate


def item(i,score,tier="independent",metric="mean_score",name="SWE-bench Verified",split="test",month=1):
    return dict(assessment_id=i,record_id=i,source_tier=tier,score=score,
                details=dict(benchmark=name,metric=metric,split=split),source="lab",
                title="Report",review="unreviewed",url="https://example.org",
                evaluation_date=datetime(2025,month,1,tzinfo=timezone.utc) if month else None)


def family(*rows):
    return s.family_result("GPT","4",rows,s.FIELDS["bug_fixing"],claims.measure)[0]


def test_primary_metric_split_direction_and_unknowns():
    for tier in ["vendor","independent"]:
        f = family(item(1,0,tier))
        assert f[tier]["value"]==0 and f["gap_points"] is None
        assert f["vendor" if tier=="independent" else "independent"] is None
        assert f["evidence"]["label"]=="very low"
    for alt in [dict(name="B"),dict(metric="other"),dict(split="dev"),dict(split=None)]:
        assert family(item(1,.5),item(2,.9,"vendor",**alt))["gap_points"] is None
    assert family(item(1,.5,split=None),item(2,.6,"vendor",split=None))["gap_points"] is None
    f = family(item(1,.5),item(2,.95,metric="best"),item(3,.57,"vendor"),item(4,1,"community"))
    assert f["gap_points"]==7 and f["independent"]["record_ids"]==[1]
    assert f["evidence"]["records"]==3
    assert s.display(1800.12,"points")==1800.12 and s.display(None,"percent") is None
    assert s.display(3,"proportion") is None


def test_quarters_and_topics():
    f=family(item(1,.6),item(2,.5,month=7),item(3,.8,month=10),item(4,1,month=None))
    assert [x["value"] for x in f["timeline"]]==[60,60,60,80]
    assert f["undated"]==1 and f["independent"]["value"]==100
    assert family(item(1,.6),item(2,.5))["timeline"]==[]
    topics=s.trends([("new",8,0),("small",10,4),("valid",6,5)])
    assert [t["change_pct"] for t in topics]==[None,20] and topics[0]["is_new"]


def test_summary_and_topic_verification(monkeypatch):
    monkeypatch.setenv("ATLAS_AI","false")
    db=MagicMock()
    db.execute.return_value.fetchone.return_value=None
    ai=helpers.Helper(db)
    facts=dict(models=[dict(model="GPT 4",independent="70%")])
    fallback="Independent tests report 70% for GPT 4."
    assert s.summary(ai,facts,"hash",fallback)["status"]=="disabled"
    ai.key="mock"
    ai.ask=MagicMock()
    for response in [None, fallback.replace("70","99"),fallback.replace("GPT","Claude"),"GPT 4 is best."]:
        ai.ask.return_value=response
        assert s.summary(ai,facts,"hash",fallback)["source"]=="template"
    ai.ask.return_value=fallback
    assert s.summary(ai,facts,"hash",fallback)["source"]=="ai"
    ai.ask.return_value=[dict(input="a",topic="invented"),dict(input="b",topic="Debugging")]
    assert set(ai.classify("topic",{"a","b"}))=={"b"}


@pytest.mark.skipif(os.getenv("ATLAS_ISOLATED_TEST")!="1",reason="temporary PostgreSQL only")
def test_snapshot_api_and_changes(monkeypatch):
    monkeypatch.setenv("ATLAS_AI","false")
    with psycopg.connect(autocommit=True) as db:
        db.execute("CREATE SCHEMA snapshot_test")
        db.execute("SET search_path=snapshot_test")
        monkeypatch.setenv("PGOPTIONS","-c search_path=snapshot_test")
        migrate(db)
        ai=helpers.Helper(db)
        groups={("bug_fixing","GPT","4"):[item(1,.6)]}
        def write():
            with db.transaction():
                s.write(db,ai,groups,claims.measure)
            return db.execute("SELECT changed_at FROM dashboard_snapshots WHERE domain='bug_fixing'").fetchone()[0]
        first=write()
        assert write()==first
        groups["bug_fixing","GPT","4"][0]["score"]=.65
        assert write()>first
        ai.key="mock"
        ai.ask=MagicMock(return_value=None)
        assert write()
        async def verify():
            async with TestClient(TestServer(app())) as client:
                overview=await (await client.get("/api/dashboard")).json()
                assert overview["domains"] and overview["default_domain"]
                r=await (await client.get("/api/dashboard?domain=bug_fixing")).json()
                assert r["summary"]["source"]=="template"
                assert r["families"][0]["independent"]["value"]==65
                assert set("domains domain tiles families insights summary trending sources includes_demo_data generated_at".split())<=r.keys()
                assert (await client.get("/api/dashboard?domain=missing")).status==404
        asyncio.run(verify())


def test_archive_primary_requires_digest_and_exact_row(tmp_path,monkeypatch):
    import zipfile
    monkeypatch.setattr(s,"DATA",tmp_path)
    key="1"*32
    folder=tmp_path/"staging"/key
    folder.mkdir(parents=True)
    path=folder/"benchmark_data.zip"
    member="mystery_game_puzzles.csv"
    with zipfile.ZipFile(path,"w") as z:
        z.writestr(member,"id,mean_score,Best score (across scorers)\na,0.42,0.98\nb,0.51,0.99\n")
    row=dict(item(1,.98),source="epoch",source_id=member+":a",domain=None,batch_id=key,
             details=dict(member=member,metric="Best score (across scorers)"),checksum=s.digest(path.read_bytes()))
    bad=dict(row,checksum="wrong")
    missing=dict(row,source_id=member+":other")
    s.enrich([row,bad,missing])
    assert row["primary"]==.42 and row["domain"]=="game_development"
    for r in (bad,missing):
        assert "primary" not in r
        assert s.family_result("GPT","4",[r],s.FIELDS["game_development"],claims.measure)[0]["independent"] is None
