import io
import json
import zipfile
from unittest.mock import MagicMock

import pytest

from atlas.workers import clean, consumer, store
from atlas.ingestion.ingest import marker, save


def make_zip(name="scores.csv"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(name, "id,Model version,Score,Source link,License\n1,Atlas,42,https://test.org/p,CC0\n2,B,invalid,,\n")
    return buffer.getvalue()


def fixtures(score=75):
    return {
        "algolia.json": json.dumps({"hits": [
            {"objectID": "8", "title": "  Show HN:  Web   app ", "points": 7, "num_comments": 4,
             "created_at": "2025-01-01T01:00:00+01:00", "url": "https://test.org/hn"},
            {"points": "invalid"}]}).encode(),
        "story-0.json": b'{"id":8,"title":"duplicate","time":100}',
        "topstories.json": b'[8]',
        "repositories.json": json.dumps({"items": [
            {"full_name": "Org/Project", "html_url": "https://github.com/Org/Project",
             "readme": "# **Read** <b>me</b>", "topics": ["debugging"], "stargazers_count": 9,
             "release_count": 2, "pushed_at": "2025-01-01T00:00:00Z"}, {"id": 9}]}).encode(),
        "verified.json": b'[{"name":"submission","metadata":{"model":"X","date":"2025-02-01"}},{"name":"other","resolve_rate":0.4},{}]',
        "polyglot_leaderboard.yml": f"- model: A\n  dirname: known\n  pass_rate_2: {score}\n  total_cost: 5\n- model: B\n- bad".encode(),
        "benchmark_data.zip": make_zip(),
        "inbox-7.csv": (b"source_id,title,source_url,evidence_status,autonomous_steps,evaluated_steps,score\n"
                        b"1,Game,https://test.org/a,author_reported,2,4,0\n"
                        b"2,Other,https://test.org/b,,,,\n"
                        b"3,Other,https://test.org/b,,,,bad\n")
    }


def create_batch(staging, key, score=75):
    batch = staging / key
    batch.mkdir()
    files = []
    for name, body in fixtures(score).items():
        meta = save(batch / name, body)
        if name.endswith(".csv"):
            meta["inbox_name"] = "manual.csv"
        else:
            meta.update(url="https://test.org/" + name, status=200)
        files.append(meta)
    marker(batch / "manifest.json", dict(batch_id=key, files=files, staged_at=meta["fetched_at"]))
    return json.dumps(dict(batch_id=key, manifest=f"{key}/manifest.json")).encode()


def test_all_sources(tmp_path):
    key = "a"*32
    body = create_batch(tmp_path, key)
    assert store.envelope(body, key) == key
    folder = tmp_path / key
    files = store.verified(folder, json.loads((folder/"manifest.json").read_bytes()))
    rows, errors, seen = clean.clean_batch(files)
    assert len(errors) == 6 and len(rows) == seen-7
    hn, assessment = rows["hn", "8"]
    assert assessment is None and hn["source_tier"] == "community"
    assert hn["title"] == "Web app" and hn["domain"] == "web_development"
    assert hn["published_at"] == "2025-01-01T00:00:00+00:00"
    assert hn["details"] == {"points": 7, "comments": 4}
    gh, assessment = rows["github", "org/project"]
    assert assessment is None and gh["clean_text"] == "Read me"
    assert gh["details"]["stars"] == 9 and gh["details"]["release_count"] == 2
    assert gh["domain"] == "bug_fixing" and gh["evidence_status"] == "unreviewed"
    assert rows["aider", "known"][1]["pass_rate"] == 75
    assert rows["aider", "known"][1]["cost"] == 5
    b = next(a for _, a in rows.values() if a and a["model_version"] == "B")
    assert b["cost"] is b["pass_rate"] is b["autonomy_pct"] is None
    assert rows["swebench", "submission"][1]["model_version"] == "X"
    assert rows["swebench", "submission"][1]["resolve_rate"] is None
    assert rows["swebench", "other"][1]["resolve_rate"] == 0.4
    epoch = rows["epoch", "scores.csv:1"][1]
    assert (epoch["license"],epoch["source_url"],epoch["score"]) == ("CC0","https://test.org/p",42)
    csv = rows["inbox", "1"][1]
    assert csv["autonomy_pct"] == 50 and csv["score"] == 0 and csv["evidence_status"] == "author_reported"
    assert rows["inbox","2"][1]["evidence_status"] == "unreviewed"
    assert rows["inbox","2"][1]["domain"] is None


@pytest.mark.parametrize("name", ["../escape.csv", "/bad.csv", "C:\\bad.csv", "a/../bad.csv"])
def test_unsafe_zip(name):
    with pytest.raises(ValueError):
        list(clean.epoch_items(make_zip(name)))


def test_limits(monkeypatch):
    monkeypatch.setitem(clean.LIMIT, "archive_bytes", 1)
    with pytest.raises(ValueError):
        list(clean.epoch_items(make_zip()))
    with pytest.raises(ValueError):
        list(clean.items("inbox", "inbox-1.csv", b"title\nA\n"))


def test_database_down_keeps_delivery(monkeypatch):
    stop = MagicMock()
    stop.is_set.side_effect = [False, False, True]
    monkeypatch.setattr(consumer.psycopg, "connect", MagicMock(side_effect=consumer.psycopg.OperationalError))
    assert consumer.execute("a"*32, None, stop)[0] == "retry"
    assert [c.args[0] for c in stop.wait.call_args_list] == [1, 2]


def test_failed_confirm_never_rejects_original():
    ch = MagicMock()
    ch.basic_publish.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        consumer.settle(ch, "q", MagicMock(), MagicMock(message_id="a"*32), b"x", "dead")
    ch.basic_reject.assert_not_called()
    ch.basic_ack.assert_not_called()


def test_epoch_declared_score_and_license():
    meta = dict(path="benchmark_data.zip", fetched_at="2025-01-01", url="https://test.org/zip")
    row = {"Model version":"A", "mean_score":"0.5", "Best score (across scorers)":"0.9"}
    record, assessment = clean.normalize("epoch", row, meta, "gpqa_diamond.csv", "CC-BY-4.0")
    assert assessment["score"] == .9 and assessment["license"] == "CC-BY-4.0"
    row["Best score (across scorers)"] = ""
    updated, assessment = clean.normalize("epoch", row, meta, "gpqa_diamond.csv")
    assert assessment["score"] is None and updated["source_id"] == record["source_id"]


def test_unknown_and_source_priority():
    meta = dict(path="story-1.json", fetched_at="2026-01-01", url="https://test.org/item")
    record, assessment = clean.normalize("hn", dict(id=19,title="Show HN: Example",time=0,
        evidence_status="independently_reproduced",source_tier="independent",score=0), meta)
    assert assessment is None and record["evidence_status"] == "unreviewed"
    assert record["published_at"] == "1970-01-01T00:00:00+00:00"
    assert record["details"] == {"points":0,"comments":None}
    assert record["domain"] is None


def test_envelope_rejects_traversal():
    key = "a"*32
    with pytest.raises(ValueError):
        store.envelope(json.dumps({"batch_id":key,"manifest":"../manifest.json"}), key)


@pytest.mark.parametrize("field", ["web_development", "game_development", "math_reasoning"])
def test_field_searches(field):
    from atlas.ingestion.ingest import SOURCES
    payloads = []
    for prefix, envelope in [
        ("algolia", {"hits": [{"objectID": "12", "title": "AI tools"}]}),
        ("repositories", {"items": [{"full_name": "AI/tools", "html_url": "https://example.org"}]}),
    ]:
        path = f"{prefix}-{field}.json"
        meta = dict(path=path, fetched_at="2026-01-01", url=SOURCES[path])
        assert field.split("_")[0] in meta["url"]
        payloads.append((clean.source_for(path), meta, json.dumps(envelope).encode()))
    rows, errors, seen = clean.clean_batch(payloads)
    assert not errors and seen == len(rows) == 2
    for record, assessment in rows.values():
        assert record["domain"] == field and assessment is None


def test_benchmark_fields():
    for member in ["frontiermath_tier_4.csv", "math_level_5.csv", "gsm8k_external.csv"]:
        assert clean.domain_for(member) == "math_reasoning"
    assert clean.domain_for("mystery_game_puzzles.csv") is None
