"""Shared ingestion and worker utilities."""
import hashlib
from functools import cache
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


@cache
def source_config():
    import yaml
    return yaml.safe_load((Path(__file__).resolve().parents[1]/"config/sources.yaml").read_bytes())


def source_states():
    """The API and exporter only read atomically replaced scheduler reports."""
    import json
    for source, config in source_config().items():
        try:
            state = json.loads((DATA/"staging"/".schedule"/f"{source}.json").read_bytes())
        except (OSError, ValueError):
            state = {}
        yield dict(source=source, label=config["label"], tier=config["tier"],
                   **{key:state.get(key) for key in (
                       "status","checked","success","changed","due","interval","duration",
                       "runs_ok","runs_failed","unchanged","quota","demo","published")})


SOURCE_COUNTS = """
SELECT CASE WHEN source='ranking' THEN 'hn' ELSE source END AS feed,count(*)
FROM records GROUP BY 1
"""


def source_health(state, timestamp):
    if state["status"] == "disabled":
        return "disabled"
    if state["status"] == "failed":
        return "failed"
    if state["due"] and timestamp > state["due"] + 60:
        return "delayed"
    if not state["success"]:
        return "waiting"
    if state["status"]=="backoff":
        return "delayed"
    return "healthy"
