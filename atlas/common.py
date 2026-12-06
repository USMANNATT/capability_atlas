import hashlib
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CFG = yaml.safe_load((ROOT / "config/fetch.yaml").read_text())
UA = "CapabilityAtlas/1.0 (+https://github.com/USMANNATT/city-pulse)"
SOURCES = ("vendor", "swebench", "epoch", "hn", "github")


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def digest(body):
    return hashlib.sha256(body).hexdigest()


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8") as f:
        f.write(content)
    os.replace(f.name, path)


def records(source):
    path = DATA / "normalized" / f"{source}.jsonl"
    return [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []


def summary(counts):
    print(" ".join(f"{k}={counts.get(k, 0)}" for k in ("fetched","saved","skipped","rejected","errors")))


class Downloads:
    def __init__(self, source):
        self.source = source
        self.last = 0
        self.rules = {}
        self.delay = max(3, CFG["delay"])

    def request(self, url, headers):
        for attempt in range(CFG["attempts"]):
            time.sleep(max(0, self.last + self.delay - time.monotonic()))
            try:
                response = requests.get(url, headers={"User-Agent": UA, **headers}, timeout=(5, 20), allow_redirects=False)
            finally:
                self.last = time.monotonic()
            if response.status_code not in (403,429) and response.status_code < 500:
                return response
            wait = self.delay * 2**attempt
            retry = response.headers.get("Retry-After")
            if retry:
                wait = max(wait, int(retry) if retry.isdigit() else parsedate_to_datetime(retry).timestamp()-time.time())
            if response.headers.get("X-RateLimit-Remaining") == "0":
                wait = max(wait, float(response.headers.get("X-RateLimit-Reset",0))-time.time())
            if wait > CFG["max_wait"] or attempt+1 == CFG["attempts"]:
                raise ValueError(f"HTTP {response.status_code}; deferred ({wait:.0f}s retry interval)")
            time.sleep(wait)

    def get(self, url, ext):
        origin = urlsplit(url)
        base = f"{origin.scheme}://{origin.netloc}"
        if base not in self.rules:
            robot = self.request(base+"/robots.txt", {})
            if robot.status_code not in (200,404,410):
                raise ValueError(f"robots.txt unavailable: {robot.status_code}")
            rule = RobotFileParser()
            rule.parse(robot.text.splitlines() if robot.status_code == 200 else [])
            self.rules[base] = rule
            self.delay = max(self.delay, rule.crawl_delay(UA) or 0)
        if not self.rules[base].can_fetch(UA,url):
            raise ValueError("robots.txt disallows URL")
        key = digest(url.encode())[:20]
        index = DATA / ".atlas-cache" / self.source / (key+".json")
        old = json.loads(index.read_text()) if index.exists() else {}
        headers = {}
        if old and (ROOT/old["raw_path"]).exists():
            for h,k in [("If-None-Match","etag"),("If-Modified-Since","modified")]:
                if old.get(k): headers[h] = old[k]
        if base == "https://api.github.com" and os.getenv("GITHUB_TOKEN"):
            headers["Authorization"] = "Bearer "+os.environ["GITHUB_TOKEN"]
        r = self.request(url,headers)
        if r.status_code == 304:
            return (ROOT/old["raw_path"]).read_bytes(), old
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code} (redirects not followed)")
        body = r.content
        checksum = digest(body)
        if old.get("checksum") == checksum and (ROOT/old["raw_path"]).is_file():
            return body, old
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = DATA / "raw" / self.source / f"{stamp}_{key}.{ext}"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f: f.write(body)
        meta = dict(url=url,raw_path=str(path.relative_to(ROOT)),checksum=checksum,fetched_at=now(),
                    etag=r.headers.get("ETag"),modified=r.headers.get("Last-Modified"),next=r.links.get("next",{}).get("url"))
        write(index,json.dumps(meta))
        return body,meta
