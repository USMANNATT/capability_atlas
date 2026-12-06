"""Render the curated web-development sample, offline unless explicitly checking links."""
import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "showcase"
PREVIEW = ROOT / "data/capability_atlas/preview.html"
COMPANIES = ("OpenAI", "Anthropic", "Google")


def checked_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", parts.netloc)
            or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in url)):
        raise ValueError(f"Invalid review URL: {url!r}")
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def probe(url):
    try:
        with build_opener(NoRedirect).open(Request(url, method="HEAD"), timeout=5) as resp:
            code = resp.status
    except HTTPError as exc:
        code = exc.code
        exc.close()
    except OSError:
        return "Could not verify"
    return f"HTTP {code} received" + (" · Could not verify" if code >= 300 else "")


def anchor(label, url):
    return f'<a href="{escape(checked_url(url), quote=True)}" rel="noreferrer">{escape(label)}</a>'


def card(project, extracts, checks):
    p = project
    companies = {tool["company"] for tool in p["tools"]}
    if not companies <= set(COMPANIES):
        raise ValueError("Unexpected company")
    tools = "".join(f'<li>{escape(t["company"])} · <b>{escape(t["product"])}</b> · Model: {escape(t["model"] or "Not stated")}</li>' for t in p["tools"])
    links = p["links"]
    actions = []
    for label in dict.fromkeys(["Live website", "Repository", "Original account", *links]):
        if label not in links:
            actions.append(f'<span class="absent">{escape(label)}: Not provided</span>')
            continue
        url = links[label]
        actions.append(f'<span>{anchor(label, url)}<small>{escape(checks.get(url, "Not checked"))}</small></span>')
    evidence = "".join(f'<li>“{escape(e["excerpt"])}” — {anchor("Source", e["source"])}</li>' for e in extracts)
    details = "".join(f'<dt>{label}</dt><dd>{escape(p[key])}</dd>' for label, key in [
        ("What AI built", "ai"), ("What the human did", "human"),
        ("What this demonstrates", "demonstrates"), ("What it does NOT establish", "limits")])
    return f'''<article data-companies="{' '.join(sorted(companies))}">
    <small>{escape(p["published"])} · {escape(p["stage"])} · {escape(p["status"])}</small>
    <h2>{escape(p["name"])}</h2><p>{escape(p["purpose"])}</p><ul class="tools">{tools}</ul>
    <dl>{details}</dl><details><summary>Supporting excerpts</summary><ul>{evidence}</ul></details>
    <footer>{''.join(actions)}</footer></article>'''


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--check-links", action="store_true")
    args = cli.parse_args()
    projects = json.loads((DATA / "reviewed.json").read_text())
    extracts = json.loads((DATA / "sources/extracts.json").read_text())
    cache = DATA / "sources/http.json"
    if args.check_links:
        urls = sorted({checked_url(u) for p in projects for u in p["links"].values()} |
                      {checked_url(e["source"]) for group in extracts.values() for e in group})
        with ThreadPoolExecutor(max_workers=4) as pool:
            checks = dict(zip(urls, pool.map(probe, urls)))
        cache.write_text(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(),
                                     "responses": checks}, indent=2) + "\n")
    snapshot = json.loads(cache.read_text()) if cache.exists() else {"responses": {}, "checked_at": "Not checked"}
    cards = "".join(card(p, extracts[p["name"]], snapshot["responses"]) for p in projects)
    buttons = "".join(f'<button aria-pressed="{str(c == "All").lower()}">{c}</button>' for c in ("All", *COMPANIES))
    document = (DATA / "layout.html").read_text().replace("<!--FILTERS-->", buttons).replace("<!--DATE-->", escape(snapshot["checked_at"][:10])).replace("<!--CARDS-->", cards)
    PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    PREVIEW.write_text(document, encoding="utf-8")
    print(f"{len(projects)} reviewed projects → {PREVIEW}")


if __name__ == "__main__":
    main()
