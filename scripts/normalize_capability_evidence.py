#!/usr/bin/env python3
"""Validate and normalize the saved Step 1 sample into the Step 2 contract."""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from pathlib import Path

from evidence_schema import JSON_SCHEMA, extract_explicit_links, render_preview, validate_records

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "capability_atlas"
INPUT = OUT / "evidence.json"
VALIDATED = OUT / "validated_evidence.json"
QUARANTINE = OUT / "quarantine.json"
PREVIEW = OUT / "preview-step2.html"
SCHEMA = ROOT / "docs" / "evidence.schema.json"
LINK_CHECKS = OUT / "link_checks.json"


def check_public_links(records: list[dict[str, object]], limit: int = 30) -> dict[str, str]:
    """Perform one bounded, body-free public check per unique explicit URL."""
    urls: list[str] = []
    for record in records:
        for values in extract_explicit_links(record).values():
            for url in values:
                if url not in urls:
                    urls.append(url)
    results: dict[str, str] = {}
    for url in urls[:limit]:
        request = Request(url, method="HEAD", headers={"User-Agent": "CapabilityAtlas/0.1 (manual link review)"})
        try:
            with urlopen(request, timeout=5) as response:
                results[url] = f"Verified (HTTP {response.status})" if 200 <= response.status < 400 else "Could not verify"
        except HTTPError as error:
            if error.code not in (405, 501):
                results[url] = "Could not verify"
                continue
            try:
                fallback = Request(url, method="GET", headers={"Range": "bytes=0-0", "User-Agent": "CapabilityAtlas/0.1 (manual link review)"})
                with urlopen(fallback, timeout=5) as response:
                    response.read(1)
                    results[url] = f"Verified (HTTP {response.status})" if 200 <= response.status < 400 else "Could not verify"
            except (HTTPError, URLError, TimeoutError, OSError):
                results[url] = "Could not verify"
        except (URLError, TimeoutError, OSError):
            results[url] = "Could not verify"
    for url in urls[limit:]:
        results[url] = "Could not verify (check limit reached)"
    return results


def main() -> int:
    raw = json.loads(INPUT.read_text(encoding="utf-8"))
    accepted, duplicates, quarantine = validate_records(raw)
    VALIDATED.write_text(json.dumps(accepted, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    QUARANTINE.write_text(json.dumps(quarantine, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    SCHEMA.write_text(json.dumps(JSON_SCHEMA, indent=2) + "\n", encoding="utf-8")
    link_checks = check_public_links(accepted)
    LINK_CHECKS.write_text(json.dumps(link_checks, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    render_preview(accepted, PREVIEW, link_status=link_checks)
    print(f"Input records: {len(raw)}")
    print(f"Accepted: {len(accepted)}")
    print(f"Duplicates skipped: {duplicates}")
    print(f"Quarantined: {len(quarantine)}")
    print(f"Explicit links checked: {len(link_checks)}")
    print(f"Links verified: {sum(value.startswith('Verified') for value in link_checks.values())}")
    print(f"Links needing manual verification: {sum(value.startswith('Could not verify') for value in link_checks.values())}")
    print(f"Validated output: {VALIDATED}")
    print(f"Quarantine report: {QUARANTINE}")
    return 0 if accepted and not quarantine else 1


if __name__ == "__main__":
    raise SystemExit(main())
