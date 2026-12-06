import copy
import json
import unittest
from pathlib import Path

from scripts.evidence_schema import extract_explicit_links, validate_records


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads((ROOT / "data/capability_atlas/evidence.json").read_text(encoding="utf-8"))


class EvidenceSchemaTests(unittest.TestCase):
    def test_valid_github_record(self):
        accepted, duplicates, quarantine = validate_records([SAMPLE[0]])
        self.assertEqual((len(accepted), duplicates, len(quarantine)), (1, 0, 0))
        self.assertEqual(accepted[0]["schema_version"], "1.0")

    def test_valid_hacker_news_record(self):
        hn = next(record for record in SAMPLE if record["source"] == "hacker_news")
        accepted, _, quarantine = validate_records([hn])
        self.assertEqual(len(accepted), 1)
        self.assertFalse(quarantine)

    def test_missing_optional_fields_are_unknown(self):
        record = copy.deepcopy(SAMPLE[0])
        record.update(project_url=None, company=None, model_version=None, human_assistance=None)
        accepted, _, quarantine = validate_records([record])
        self.assertEqual(len(quarantine), 0)
        self.assertIsNone(accepted[0]["model_version"])
        self.assertIsNone(accepted[0]["company"])

    def test_missing_required_identifier_is_quarantined(self):
        record = copy.deepcopy(SAMPLE[0])
        record["source_id"] = ""
        accepted, _, quarantine = validate_records([record])
        self.assertEqual(len(accepted), 0)
        self.assertIn("at least 1 character", quarantine[0]["reason"])

    def test_invalid_timestamp_and_url_are_quarantined(self):
        record = copy.deepcopy(SAMPLE[0])
        record["published_at"] = "not-a-timestamp"
        record["source_url"] = "file:///unsafe"
        accepted, _, quarantine = validate_records([record])
        self.assertEqual(len(accepted), 0)
        self.assertTrue(quarantine)

    def test_duplicate_source_identifier_is_skipped(self):
        accepted, duplicates, quarantine = validate_records([SAMPLE[0], SAMPLE[0]])
        self.assertEqual((len(accepted), duplicates, len(quarantine)), (1, 1, 0))

    def test_unsupported_claim_stays_unreviewed(self):
        record = copy.deepcopy(SAMPLE[0])
        record["evidence_excerpt"] = None
        record["reported_outcome"] = None
        record["evidence_status"] = "reported"
        accepted, _, quarantine = validate_records([record])
        self.assertEqual(len(quarantine), 0)
        self.assertEqual(accepted[0]["evidence_status"], "unreviewed")

    def test_link_inventory_uses_only_explicit_urls(self):
        record = copy.deepcopy(SAMPLE[0])
        record["project_url"] = "https://example.test/live"
        record["evidence_excerpt"] = "Try the demo at https://example.test/demo and see https://github.com/example/project."
        links = extract_explicit_links(record)
        self.assertIn("https://github.com/example/project", links["repository"])
        self.assertIn("https://example.test/live", links["live_site"])
        self.assertIn("https://example.test/demo", links["demo"])
        self.assertNotIn("https://example.test/guessed", sum(links.values(), []))

    def test_explicit_model_name_is_retained_but_not_invented(self):
        record = copy.deepcopy(SAMPLE[0])
        record["title"] = "Qwen3.6-35B-A3B: Agentic coding power"
        accepted, _, quarantine = validate_records([record])
        self.assertFalse(quarantine)
        self.assertEqual(accepted[0]["model_version"], "Qwen3.6-35B-A3B")
        record["title"] = "A useful coding project"
        accepted, _, quarantine = validate_records([record])
        self.assertFalse(quarantine)
        self.assertIsNone(accepted[0]["model_version"])


if __name__ == "__main__":
    unittest.main()
