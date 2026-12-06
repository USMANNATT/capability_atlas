#!/usr/bin/env python3
"""Verify Step 1 outputs without contacting any API."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "capability_atlas"
records = json.loads((OUT / "evidence.json").read_text(encoding="utf-8"))
assert isinstance(records, list) and records, "no cleaned records"
assert len({(r["source"], r["source_id"]) for r in records}) == len(records), "duplicate cleaned IDs"
for field in ("source", "source_id", "title", "source_url", "evidence_status", "limitations"):
    assert all(field in record for record in records), f"missing field: {field}"
manifest = [(json.loads(line)) for line in (OUT / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
assert manifest, "empty manifest"
for entry in manifest:
    path = ROOT / entry["raw_path"]
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry["sha256"], f"checksum mismatch: {path}"
print(f"Verified {len(records)} unique cleaned records and {len(manifest)} raw manifest entries.")
print("Saved JSON parses; raw SHA-256 checksums match; duplicate IDs are absent.")
