"""Rank copy-verified layer 1 scores, other layer 1 by date, then within-source popularity."""
import json
from collections import Counter
from html import escape
from urllib.parse import urlsplit

from .common import DATA, ROOT, SOURCES, records, summary, write
from .extract_vendor import cache_path, verify


def main():
    rows=[r for s in SOURCES for r in records(s)]
    for r in rows:
        if r["source"]=="vendor":
            path=cache_path(r["description_or_text"])
            if path.exists():
                item=verify(json.loads(path.read_text()),r["description_or_text"])
                r["extraction"]=item
    maxima={}
    for r in rows:
        key=r["source"]
        value=r["metrics"].get("points",r["metrics"].get("stars"))
        if value is not None: maxima[key]=max(maxima.get(key,0),value)

    def rank(r):
        source=r["source"]
        value=r["metrics"].get("points",r["metrics"].get("stars"))
        if r["source_tier"]=="community":
            return (0,value/maxima[source] if value is not None and maxima.get(source) else -1,r["published_at"] or "")
        verified = r.get("extraction",{}).get("score") is not None or r.get("excerpt_verified")
        return (2 if verified else 1,0,r["published_at"] or "")

    rows.sort(key=rank,reverse=True)
    counts=Counter(r["source"] for r in rows)
    tiers=Counter(r["source_tier"] for r in rows)
    top=rows[:20]
    payload=json.dumps(top,ensure_ascii=False,indent=2)
    write(DATA/"preview/top20.json",payload+"\n")
    cards=[]
    for r in top:
        tier=r["source_tier"]
        layer="2" if tier=="community" else "1"
        metric="unknown"
        for key,label in (("points","points"),("stars","stars"),("resolve_rate","resolve rate (%)"),("percent_correct","percent correct")):
            if r["metrics"].get(key) is not None:
                metric=f"{label}: {r['metrics'][key]}"
                break
        x=r.get("extraction",{})
        if x.get("score") is not None: metric=f"{x['benchmark_name']}: {x['score']} {x['score_unit'] or '(unit unknown)'}"
        url=r["source_url"]
        if urlsplit(url).scheme not in ("https","http") or not urlsplit(url).hostname: raise ValueError("unsafe URL")
        fields={"Key metric":metric,"Domain":r["domain"],"Published":r["published_at"],"Fetched":r["fetched_at"],"Review":r["review_status"]}
        details="".join(f"<dt>{k}</dt><dd>{escape(str(v) if v is not None else 'unknown')}</dd>" for k,v in fields.items())
        notice="<p>What people are talking about, not what AI can do.</p>" if layer=="2" else ""
        cards.append(f'<article data-tier="{tier}" data-layer="{layer}"><small>{escape(r["source"])} · <b>{tier}</b></small><h2>{escape(r["title"])}</h2>{notice}<dl>{details}</dl><footer><a href="{escape(url,quote=True)}">Original source</a></footer></article>')
    style=(ROOT/"showcase/layout.html").read_text().split("<style>",1)[1].split("</style>",1)[0]
    totals=" · ".join(f"{s}: {counts[s]}" for s in SOURCES)+" | "+" · ".join(f"{t}: {tiers[t]}" for t in ("vendor","independent","community"))
    safe_payload=payload.replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    page=f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Capability Atlas · Top 20</title>
<style>{style} article[data-layer="2"]{{border-left:5px solid #a4671a}}small b{{background:#e1eadd;padding:.2rem .5rem;border-radius:1rem}}select{{padding:.5rem}}</style>
<header><b>Capability Atlas</b><h1>Evidence &amp; discovery</h1><p>{totals}</p>
<p>Top 20 overall: Layer 1 scores with verified excerpts first, then other Layer 1 records by publication date (unknown last). Community signals follow, ranked by points or stars divided by the highest value in their own source. These ranks are not capability scores.</p></header>
<nav><label>Layer <select id="layer"><option value="">All</option><option value="1">Capability</option><option value="2">Discovery</option></select></label>
<label>Tier <select id="tier"><option value="">All</option><option>vendor</option><option>independent</option><option>community</option></select></label></nav>
<main>{"".join(cards)}</main><p id="empty" hidden>No matching records in the overall top 20.</p>
<script type="application/json" id="top20">{safe_payload}</script><script>
document.onchange=()=>{{let count=0;for(const card of document.querySelectorAll('article')){{card.hidden=Array.from(document.querySelectorAll('select')).some(s=>s.value && s.value!==card.dataset[s.id]);if(!card.hidden)count++}}document.querySelector('#empty').hidden=count!==0}};
</script></html>'''
    write(DATA/"capability_atlas/preview.html",page)
    summary(dict(fetched=len(rows),saved=len(top),skipped=len(rows)-len(top)))


if __name__=="__main__": main()
