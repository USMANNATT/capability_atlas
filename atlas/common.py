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
