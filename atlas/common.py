"""Shared ingestion and worker utilities."""
import hashlib
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
UA = "CapabilityAtlas/1.0 (+https://github.com/USMANNATT/city-pulse)"


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(body):
    return hashlib.sha256(body).hexdigest()


def discovery_searches():
    """Share staged filenames and field keys between producer and consumers."""
    import yaml

    path = Path(__file__).resolve().parents[1] / "config/discovery.yaml"
    for field, queries in yaml.safe_load(path.read_bytes()).items():
        yield f"algolia-{field}.json", field, "algolia.json", queries["hn"]
        yield f"repositories-{field}.json", field, "repositories.json", queries["github"]
