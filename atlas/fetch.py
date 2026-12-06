"""Collect one source. No external project code is imported or executed."""
import argparse
import csv
import io
import json
import re
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

import requests
import yaml
from bs4 import BeautifulSoup

from .common import CFG, DATA, ROOT, SOURCES, Downloads, digest, now, records, summary, write


def clean(value):
    if not value: return None
    soup = BeautifulSoup(value, "html.parser")
    for tag in soup.select("script,style,nav,header,footer"): tag.decompose()
    text = (soup.select_one("article,main") or soup).get_text(" ",strip=True)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)",r"\1",text)
    return " ".join(text.split()) or None


def record(source, meta, sid, title, url, text=None, date=None, metrics=None, **extra):
    if not sid or not title or urlsplit(url).scheme not in ("http","https") or not urlsplit(url).hostname:
        raise ValueError("missing identifier, title or HTTP source URL")
    tier = {"vendor":"vendor","swebench":"independent","epoch":"independent"}.get(source,"community")
    description = clean(text)
    haystack = f"{title} {description or ''}".lower()
    domain = next((d for d,terms in CFG["domains"].items() if any(t in haystack for t in terms)),None)
    if date:
        dt = datetime.fromisoformat(date.replace("Z","+00:00"))
        date = dt.replace(tzinfo=dt.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat().replace("+00:00","Z")
    return dict(source=source,source_id=str(sid),source_tier=tier,title=" ".join(title.split()),
                source_url=url,description_or_text=description,published_at=date,fetched_at=meta["fetched_at"],
                review_status="unreviewed",domain=domain,metrics=metrics or {},raw_path=meta["raw_path"],
                checksum=meta["checksum"],**extra)


def jobs(source):
    if source == "vendor":
        for item in yaml.safe_load((ROOT/"config/vendor_sources.yaml").read_text()):
            yield item["url"],item["content_type"],item
    elif source in ("epoch","swebench"):
        yield CFG[source],("csv" if source=="epoch" else "html"),{}
    elif source == "hn":
        for term in CFG["hn_keywords"]:
            yield "https://hn.algolia.com/api/v1/search?"+urlencode(dict(query=term,tags="story",hitsPerPage=CFG["hn_per_query"],numericFilters=f"points>={CFG['hn_points']}")),"json",{}
    else:
        for topic in CFG["github_topics"]:
            yield "https://api.github.com/search/repositories?"+urlencode(dict(q=f"topic:{topic} stars:>={CFG['github_stars']}",sort="stars",per_page=CFG["repos_per_query"])),"json",{}


def candidates(source,body):
    if source == "epoch":
        lines=body.decode("utf-8-sig").splitlines(keepends=True)
        reader=csv.DictReader(lines)
        _=reader.fieldnames
        start=reader.line_num
        for row in reader:
            excerpt="".join(lines[start:reader.line_num]).strip()
            yield dict(row,excerpt=excerpt)
            start=reader.line_num
    elif source == "swebench":
        script = BeautifulSoup(body,"html.parser").select_one("script#leaderboard-data")
        if not script: raise ValueError("leaderboard-data missing")
        for board in json.loads(script.string):
            for entry in board["results"]:
                # Verify that this exact serialized row is in the downloaded script,
                # not merely that the score occurs somewhere on the page.
                literal=json.dumps(entry)
                excerpt=None
                if entry.get("resolved") is not None and literal in script.string:
                    excerpt='"resolved": '+json.dumps(entry["resolved"])
                yield dict(entry,split=board["name"],excerpt=excerpt)
    elif source == "vendor": yield body.decode("utf-8-sig")
    else: yield from json.loads(body)["hits" if source=="hn" else "items"]


def normalize(source,x,m,opt,client,counts):
    url = m["url"]
    if source == "vendor":
        soup = BeautifulSoup(x,"html.parser")
        heading = soup.find("h1")
        title = heading.get_text(" ",strip=True) if heading else opt["model"]+" model card"
        if len(clean(x) or "") < 200 or "just a moment" in title.lower(): raise ValueError("not a vendor document")
        return record(source,m,url,title,url,x,opt.get("published"),company=opt["company"],model=opt["model"])
    if source == "swebench":
        return record(source,m,x["split"]+"/"+x["folder"],f"SWE-bench {x['split']} · {x['name']}",url,
                      x.get("warning") or x.get("agent"),x.get("date"),{"resolve_rate":x.get("resolved")},split=x["split"],
                      supporting_excerpt=x["excerpt"],excerpt_verified=x["excerpt"] is not None)
    if source == "epoch":
        score = x["Percent correct"]
        return record(source,m,x["id"],"Aider Polyglot · "+x["Model version"],x.get("Source link") or url,
                      x["Source"],metrics={"percent_correct":float(score) if score else None},dataset_url=url,
                      supporting_excerpt=x["excerpt"],excerpt_verified=bool(score))
    if source == "hn":
        return record(source,m,x["objectID"],re.sub(r"^Show HN:\s*","",x["title"],flags=re.I),
                      "https://news.ycombinator.com/item?id="+x["objectID"],x.get("story_text"),x["created_at"],
                      {"points":x.get("points"),"comments":x.get("num_comments")},article_url=x.get("url"))
    releases_url = "https://api.github.com/repos/"+x["full_name"]+"/releases?per_page=100"
    release_count = 0
    pages = []
    try:
        for page in range(CFG["release_page_limit"]):
            data, page_meta = client.get(releases_url,"json")
            pages.append(page_meta["raw_path"])
            release_count += len(json.loads(data))
            if not page_meta["next"]: break
            releases_url = page_meta["next"]
            if urlsplit(releases_url).netloc != "api.github.com" or urlsplit(releases_url).scheme != "https":
                raise ValueError("unexpected pagination URL")
        else: release_count = None
    except (ValueError, requests.RequestException) as error:
        counts["errors"] += 1
        print("release count unavailable:",x["full_name"],error)
        release_count = None
    return record(source,m,x["id"],x["full_name"],x["html_url"],x.get("description"),x["created_at"],
                  {"stars":x.get("stargazers_count"),"release_count":release_count},topics=x.get("topics"),
                  last_push_date=x.get("pushed_at"),release_raw_paths=pages)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("source",choices=SOURCES)
    cli.add_argument("--one-at-a-time",action="store_true",help="Layer 1 is always sequential")
    source=cli.parse_args().source
    client=Downloads(source)
    counts=Counter()
    rows={r["source_id"]:r for r in records(source)}
    rejected=[]
    for url,ext,opt in jobs(source):
        try:
            body,meta=client.get(url,ext)
            for index,candidate in enumerate(candidates(source,body)):
                counts["fetched"]+=1
                try:
                    row=normalize(source,candidate,meta,opt,client,counts)
                    old=rows.get(row["source_id"])
                    provenance={"raw_path","checksum","fetched_at"}
                    if old and all(old.get(k)==v for k,v in row.items() if k not in provenance):
                        counts["skipped"]+=1
                    else:
                        rows[row["source_id"]]=row
                        counts["saved"]+=1
                except (KeyError,TypeError,ValueError) as error:
                    rejected.append(dict(raw_path=meta["raw_path"],index=index,reason=str(error)))
                    counts["rejected"]+=1
        except (requests.RequestException,ValueError,KeyError,OSError) as error:
            counts["errors"]+=1
            print(source,url,error,flush=True)
    write(DATA/"normalized"/f"{source}.jsonl","".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows.values()))
    write(DATA/"rejected"/f"{source}.json",json.dumps(rejected,indent=2))
    summary(counts)


if __name__=="__main__": main()
