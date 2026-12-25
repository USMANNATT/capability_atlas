"""Recover a single staged batch locally without touching RabbitMQ."""
import argparse
import json
import re

from atlas.common import DATA
from atlas.offline.worker import process


def replay(key, staging, output):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("expected a lowercase 32-digit hex batch ID")
    body = json.dumps(dict(batch_id=key, manifest=f"{key}/manifest.json")).encode()
    output.mkdir(parents=True, exist_ok=True)
    # Propagate failures to the operator without replacing an existing report.
    return process(body, key, staging, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch_id")
    key = parser.parse_args().batch_id
    print(replay(key, DATA / "staging", DATA / "normalized" / "batches"))
