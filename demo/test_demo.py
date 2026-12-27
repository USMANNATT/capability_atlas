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
