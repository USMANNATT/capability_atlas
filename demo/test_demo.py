"""Run inside the demo generator: python - < demo/test_demo.py."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from atlas import demo
from atlas.workers.clean import clean_batch
from atlas.workers.store import verified


class DemoChecks(unittest.TestCase):
    def test_rolling_capacity(self):
        with TemporaryDirectory() as tmp, patch.object(demo,"ROOT",Path(tmp)), \
                patch.dict(os.environ,DEMO_MAX_BATCHES="1",DEMO_KEEP="1"), \
                patch.object(demo.sys,"argv",["demo","burst","10"]):
            (demo.ROOT/"progress.json").write_text('{"count":999999}')
            folders = [demo.ROOT/("de"+str(i)*30) for i in range(2)]
            for folder in folders:
                folder.mkdir()
            with self.assertRaisesRegex(SystemExit,"staging full"):
                demo.main()
            folders[0].rmdir()
            demo.main()
            self.assertEqual(json.loads((demo.ROOT/"command.json").read_text()),["burst",10])

    def test_retention(self):
        demo.guard("generate")
        with TemporaryDirectory() as tmp, patch.object(demo,"ROOT",Path(tmp)), \
                demo.psycopg.connect() as db:
            # Temporary tables shadow all production names for this connection.
            for table in ("batches","records","assessments","batch_counts","batch_files",
                          "processing_errors","claims","claim_evidence"):
                db.execute(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING DEFAULTS INCLUDING IDENTITY)")
            keys = ["de"+str(i)*30 for i in range(8)]
            for i,status in enumerate(("done","failed","pending","processing","done","done","done","done")):
                key = keys[i]
                db.execute("""INSERT INTO batches(batch_id,status,source,raw_path,updated_at)
                    VALUES (%s,%s,'demo','manifest',to_timestamp(%s))""",(key,status,i))
                if i == 4:  # previously pruned raw data
                    continue
                folder = demo.ROOT/key
                folder.mkdir()
                (folder/"manifest.json").write_text(json.dumps(dict(batch_id=key,synthetic=True)))
                if i != 5:
                    (folder/"confirmed.json").touch()
            db.execute("INSERT INTO batch_counts VALUES (%s,1,1,0,0)",(keys[0],))
            self.assertEqual(demo.prune(db,1,keys[6]),2)
            expected = set(keys)-{keys[0],keys[4]}
            self.assertEqual({r[0] for r in db.execute("SELECT batch_id FROM batches")},expected)
            self.assertEqual({p.name for p in demo.ROOT.iterdir()},expected)
            self.assertEqual(db.execute("SELECT count(*) FROM batch_counts").fetchone()[0],0)
            self.assertEqual(demo.prune(db,1,keys[6]),0)

    def test_guard(self):
        demo.guard("generate")
        for k,v in dict(PGHOST="other", PGDATABASE="atlas", ATLAS_PROJECT="city-pulse",
                        ATLAS_QUEUE="atlas.batches", AMQP_URL="amqp://other",
                        DATABASE_URL="postgresql://live",ATLAS_AI="true").items():
            with patch.dict(os.environ,{k:v}), self.assertRaises(SystemExit):
                demo.guard("generate")

    def test_seed_types_and_corruption(self):
        key = "de"+"1"*30
        data = demo.payloads(key,42,1,80,0)
        self.assertEqual(data,demo.payloads(key,42,1,80,0))
        self.assertNotEqual(data,demo.payloads(key,42,2,80,0))
        for poison in (False,True):
            with TemporaryDirectory() as tmp, patch.object(demo,"ROOT",Path(tmp)):
                demo.stage(key,data,poison)
                folder = Path(tmp)/key
                manifest = json.loads((folder/"manifest.json").read_bytes())
                if poison:
                    with self.assertRaisesRegex(ValueError,"checksum mismatch"):
                        verified(folder,manifest)
                    continue
                records,errors,seen = clean_batch(verified(folder,manifest))
                self.assertFalse(errors)
                self.assertEqual(seen,len(records))
                self.assertEqual({r[0] for r in records},{"hn","github","huggingface","aider"})
                self.assertTrue(all("synthetic" in r["title"].lower() for r,_ in records.values()))

    def test_invalid_and_limits(self):
        rows = demo.payloads("de"+"2"*30,42,1,20,100)
        self.assertTrue(all("title" not in r for r in rows["algolia.json"]["hits"]))
        with patch.dict(os.environ,DEMO_INTERVAL="0"), self.assertRaises(ValueError):
            demo.generate()


if __name__ == "__main__":
    unittest.main()
