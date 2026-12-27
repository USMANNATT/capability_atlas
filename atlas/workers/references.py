"""Reference and adoption feeds never create assessments."""
import html
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET


def papers(body):
    if b"<!DOCTYPE" in body.upper():
        raise ValueError("unexpected doctype")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ValueError("invalid Atom feed") from exc
    if root.tag != "{http://www.w3.org/2005/Atom}feed":
        raise ValueError("expected Atom feed")
    for entry in root.findall("{*}entry"):
        item = {k:entry.findtext("{*}"+k) for k in ("id","title","summary","published","updated")}
        if item["id"] and "/api/errors" in item["id"]:
            raise ValueError("arXiv rejected query")
        item["authors"] = [a.findtext("{*}name") for a in entry.findall("{*}author")]
        yield item, None, None


def reference(source, row, meta):
    from atlas.workers.clean import check, string, number, utc, domain_for, RULES

    def count(key):
        value = row.get(key)
        check(value is None or type(value) is int, "invalid count")
        return number(value, True)

    text = None
    if source == "huggingface":
        key = string(row.get("id"))
        check(key and re.fullmatch(r"[\w.-]+(?:/[\w.-]+)?",key), "invalid model ID")
        title = key
        url = "https://huggingface.co/" + key
        date = row.get("createdAt")
        card = row.get("cardData")
        check(card is None or isinstance(card,dict), "invalid card")
        license = (card or {}).get("license")
        if isinstance(license,list):
            license = ", ".join(string(v) for v in license)
        details = dict(downloads=count("downloads"),likes=count("likes"),
                       license=string(license),trending_score=number(row.get("trendingScore")))
    elif source == "stackexchange":
        question = count("question_id")
        check(question and type(row.get("score")) is int, "invalid question or score")
        key = str(question)
        title = string(html.unescape(string(row.get("title")) or ""))
        url = string(row.get("link"))
        check(url and urlsplit(url).hostname=="stackoverflow.com", "invalid Stack Overflow link")
        date = row.get("creation_date")
        tags = row.get("tags")
        check(isinstance(tags,list) and all(string(tag) for tag in tags), "invalid tags")
        check(type(date) is int and count("view_count") is not None, "missing date or views")
        details = dict(topics=tags, score=row["score"],views=count("view_count"),
                       author=string((row.get("owner") or {}).get("display_name"))
                              if isinstance(row.get("owner"),dict) else None,
                       license=string(row.get("content_license")))
    else:
        url = string(row.get("id"))
        check(url and urlsplit(url).hostname=="arxiv.org" and urlsplit(url).path.startswith("/abs/"),
              "invalid arXiv link")
        key = re.sub(r"v\d+$","",urlsplit(url).path[5:])
        url = "https://arxiv.org"+urlsplit(url).path
        title = string(row.get("title"))
        text = string(row.get("summary"))
        date = row.get("published")
        authors = [string(v) for v in row["authors"]]
        check(text and authors and all(authors) and date, "missing abstract, authors or date")
        details = dict(authors=authors,updated=utc(row.get("updated")))
    check(key and title and urlsplit(url).scheme in ("https","http"), "invalid reference")
    return dict(source=source,source_id=key,title=title,clean_text=text,source_url=url,
                source_tier=RULES["tiers"][source],evidence_status="unreviewed",
                published_at=utc(date),domain=domain_for(" ".join([title,text or "",*details.get("topics",[])])),
                details=details,raw_path=meta["path"],collected_at=utc(meta["fetched_at"])), None
