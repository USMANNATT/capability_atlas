# Dashboard read API

The dashboard service reads committed PostgreSQL snapshots. It does not run a
model, join evidence, calculate scores or trigger ingestion. All timestamps
are ISO 8601 (UTC). Open the page on port 8080.

* `GET /api/dashboard` returns the overview: `domains` (array of
  `{slug,name,models_count}`), `default_domain`, `includes_demo_data` and
  `generated_at`. Counts include featured models with missing primary scores.
* `GET /api/dashboard?domain=bug_fixing` (or another listed slug) returns
  the stored field JSON plus `generated_at` = snapshot computation time, not
  HTTP request time. Missing snapshots return 404, unavailable DB returns 503.
* The page listens for `refresh` on `/ws` and polls every 30 seconds.
  The older `/api/claims` serves legacy consumers, not this page.

## Field payload

| Property | Meaning |
|---|---|
| domains | Same navigation list as the overview |
| domain | slug, name and benchmark: name, description, benchmark identifier, metric, input unit, higher_is_better |
| tiles | families, records (distinct featured evidence IDs), independent_sources (distinct independent feed names), last_checked (aggregation), last_changed (fact hash change) |
| families | Featured models in independent ranking order; no independent score sorts last |
| sources | Family ID → array of assessment references: record_id, assessment_id, source, tier, title, date, review_status, url, benchmark, scorer, raw_value, split, optional other_scorer, value, unit and historical flag |
| insights | Deterministic ranking, gap and timeline sentences |
| summary | text, source (ai/template), status (disabled/verified/rejected/unavailable) |
| trending | At most four community topics across fields, sorted by current mentions. Each includes topic, current, previous, is_new, change_pct and records (record_id, title, url, date) |
| includes_demo_data | True for the isolated synthetic pipeline. The regular worker rejects synthetic manifests. |
| generated_at | Snapshot computed_at; freshness is not a claim about the date of each test |

Each family has id, name, company, version, color, dash; independent and vendor
are null or objects containing value, unit, date, record_ids and split. A
proportion is multiplied by 100; percent values stay unchanged. Other units
are raw. The UI truncates to at most two decimals; source rows retain input
precision. No cross-scorer fallback. A missing or mismatched split, non-percent
unit or missing tier makes gap_points null, not zero. Otherwise it is vendor
minus independent. Evidence contains records, sources, tiers and label. These
counts include non-primary scorers for the featured version, not timeline-only
references. A single record is shown as very low coverage, not a verified claim.

Timeline entries contain quarter (YYYYQn), value and record_ids. Running best
covers all versions in that family on the specified independent scorer, from
the first to the last dated quarter. At least two distinct quarters are needed.
Undated primary observations are counted in undated. Release dates are not
evaluation dates. Historical source rows are marked separately.

Weekly topics count one tagged community record once, using publication time
or collection time when absent. Compare the current partial UTC week starting
Monday with the previous whole week. Baselines 1–4 are omitted; zero means new
with null change_pct. Counts are not stars, downloads or capability scores.
Configured topic totals are rebuilt in topic_mentions. Rule labels take
precedence; AI can only select one configured label or null.

The facts hash covers field facts, evidence and trends, not the checked time,
generated prose or navigation counts. Rebuilding identical facts preserves
changed_at. All domain snapshots and the overview commit together. Pushgateway
job atlas_claims exports atlas_claims_snapshot_duration_seconds,
atlas_claims_snapshot_last_success_timestamp_seconds, atlas_claims_snapshot_written
and atlas_claims_snapshot_facts_changed. Counts are per successful rebuild.

For the synthetic demo only, aggregation uses the newest ten completed batches
to bound memory independently of backlog. Demo snapshots, API and claims are
isolated from real PostgreSQL. This is not the retention limit.
