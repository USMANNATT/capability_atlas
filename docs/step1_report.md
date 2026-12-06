# Capability Atlas — Step 1 feasibility report

## Scope

This milestone tests public GitHub repository data and Hacker News discovery
data. It intentionally does not build Docker services, RabbitMQ, PostgreSQL,
workers, dashboards, or AI extraction. The weather exercises remain separate.

## Reproduction

From the repository root:

```bash
python scripts/collect_capability_evidence.py
python scripts/verify_capability_evidence.py
```

Open the local preview with:

```bash
python -m http.server 8000 --directory data/capability_atlas
```

Then visit `http://localhost:8000/preview.html` in the Codespace browser.

## Endpoints used

- GitHub REST: `https://api.github.com/search/repositories`
- Hacker News Algolia discovery: `https://hn.algolia.com/api/v1/search`
- Official Hacker News item API: `https://hacker-news.firebaseio.com/v0/item/{id}.json`

The collector saves response bytes before JSON parsing, records status,
endpoint, collection time, SHA-256, and relative raw path in a separate
manifest, and never writes authorization headers. Raw captures and generated
outputs are ignored by Git.

## Observations and limits

The run printed the actual accepted GitHub and Hacker News titles and links.
Descriptions or HN text are retained as `evidence_excerpt` and marked
`reported`; discovery results are candidates, not proof. The collector does
not infer autonomy, model versions, human involvement, success percentages,
or historical values. Absent facts remain `null` or `unknown`. Explicit GitHub
links in HN text are linked when present; no link is inferred from similar
names. This small keyword sample is not representative coverage, and public
API rate limits, changing search rankings, missing descriptions, and deleted
HN items remain uncertainties.
