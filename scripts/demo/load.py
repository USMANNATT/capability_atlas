"""Runs only inside the detached lab ingestor with a named staging volume."""
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

sys.path.insert(0,"/app")
from atlas.ingestion import ingest
from atlas.common import DATA, now
from atlas.metrics import Ingestion

if os.getenv("ATLAS_QUEUE") != "demo.batches" or not Path("/demo/load.py").exists():
    raise SystemExit("Use scripts/demo/run")
staging = DATA / "staging"
action, count = sys.argv[1], int(sys.argv[2])
last = staging / "last-synthetic"
if action == "replay":
    key = last.read_text()
    ingest.publish(dict(batch_id=key,manifest=f"{key}/manifest.json"))
    sys.exit()

stats = Ingestion()
start = time.monotonic()
ok = False
try:
    for index in range(count):
        folder = staging / uuid4().hex
        folder.mkdir()
        key = folder.name
        files = []
        # Stable workload size, distinct synthetic IDs across comparison runs.
        data = {"hits":[{"objectID":str(int(key[:16],16)*1000+i),
                         "title":f"Synthetic web development project {i}"} for i in range(250)]}
        data["hits"].append({})
        models = [{"dirname":f"demo-{key}-{i}","model":name+" math","pass_rate_2":50,
                   "url":"https://example.invalid/demo"} for i,name in enumerate(
                       ["GPT 4","GPT 4","Claude 3","Claude 3","Gemini 2","Gemini 2",
                        "Qwen 2","Qwen 2","Kimi 2","Kimi 2","Demo unknown"])]
        for source, name, value in [("algolia","algolia.json",data),
                                    ("aider","polyglot_leaderboard.yml",models)]:
            with stats.fetch(source) as values:
                body = json.dumps(value).encode()
                meta = ingest.save(folder/name,body)
                files.append(dict(meta,url="https://example.invalid/demo",status=200))
                values["bytes_fetched"] += len(body)
        ingest.marker(folder/"manifest.json",dict(batch_id=key,staged_at=now(),files=files))
        if action == "poison":
            (folder/"algolia.json").write_bytes(b"synthetic damage")
        else:
            last.write_text(key)
        ingest.deliver(folder)
        stats.published += 1
    ok = True
finally:
    stats.report(ok,time.monotonic()-start)
