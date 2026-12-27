# City Pulse · Capability Atlas

## Start here: choose ONE command

Run from the project root in the Codespace terminal. Docker must be running.
The normal pipeline **calls live APIs and consumes queued messages immediately**.
It needs the existing private `.env` settings: `ATLAS_PASSWORD`, `PGPASSWORD`
and `GF_SECURITY_ADMIN_PASSWORD`. The demo uses synthetic data only.

### 1. Normal pipeline only

```bash
docker compose -p city-pulse -f compose.yaml up -d --build --wait
```

### 2. Live demo only (recommended for testing)

```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build
```

### 3. Both pipelines together

```bash
docker compose -p city-pulse -f compose.yaml up -d --build --wait && docker compose -p atlas-demo -f compose.demo.yml up -d --build
```

Each command starts the named project(s); it does not stop another running
project. Compose starts both schedulers in the normal pipeline. **Do not start
host cron**: the old minute-17 collection job would duplicate ingestion.
The optional one-shot image is separate: run `docker compose build ingest` only
if needed for manual collection. Keep the Codespace awake.

### Open the dashboards

Allow startup time for RabbitMQ and Grafana. In Codespaces use **Ports → Open
in Browser**, or run this to print the exact private HTTPS links for your Codespace:

```bash
gh codespace ports -c "$CODESPACE_NAME"
```

| Service | Normal (local forwarding) | Demo (local forwarding) |
|---|---|---|
| Grafana | [At a glance](http://localhost:3000/d/atlas-glance) | [Live Demo](http://localhost:33000/d/atlas-live-demo) |
| Application | [8080](http://localhost:8080) | [38080](http://localhost:38080) |
| RabbitMQ | [15672](http://localhost:15672/#/queues) | [35672](http://localhost:35672/#/queues) |
| Prometheus | [9090](http://localhost:9090/targets) | [39090](http://localhost:39090/targets) |
| Pushgateway | [9091](http://localhost:9091) | Internal only |

Grafana opens in viewer mode for the demo. For demo RabbitMQ use `synthetic` /
`local-demo-only`, vhost `demo`. Normal RabbitMQ uses `atlas` and the private
`ATLAS_PASSWORD`. Never make these ports public.

### Five tests for your viva — demo only

Start option 2 or 3. Open demo Grafana and RabbitMQ → Queues → `synthetic.batches`.
Run each step separately in the same Bash terminal. Wait for the previous step
to finish before continuing. Define this shortcut once:

```bash
demo_stack() { docker compose -p atlas-demo -f compose.demo.yml "$@"; }
```

1. **Normal flow.** Run `demo_stack logs -f generator worker`. Match a generated
   batch ID to a worker's `done` log. Watch Generated, Processed and Stored records
   rise. Press Ctrl+C to leave the logs; services keep running.
2. **Worker failure and recovery.** Run `demo_stack stop worker`, then
   `demo/control burst 10`. Wait for OFFLINE and the Ready count to rise.
   Run `demo_stack start worker`. Ready should fall as workers acknowledge batches.
3. **Horizontal scaling.** Run `demo_stack up -d --scale worker=1 worker`,
   then `demo/control burst 100`. While work is waiting, run
   `demo_stack up -d --scale worker=4 worker`. Compare Active workers, Processing
   and Records / min. Restore with `demo_stack up -d --scale worker=1 worker`.
4. **Validation, duplicate and dead letter.** Run `demo/control invalid` and check
   skipped records with `demo_stack logs --tail 10 worker`. Run `demo/control duplicate`
   and look for a duplicate event with zero writes. Then run `demo/control poison`.
   After three failed checks, `synthetic.batches.dead` should increase by one.
   Wait for each event before issuing the next command.
5. **Database outage.** Run `demo_stack stop postgres`. Wait 20–30 seconds,
   then check `demo_stack logs --tail 10 worker` for `database_retry`. RabbitMQ
   holds unacknowledged deliveries. Run `demo_stack start postgres` and confirm
   PostgreSQL returns to UP and the backlog drains.

### Check or stop either pipeline without deleting data

```bash
docker compose -p city-pulse -f compose.yaml ps
docker compose -p atlas-demo -f compose.demo.yml ps
```

Stop the normal pipeline:
```bash
docker compose -p city-pulse -f compose.yaml stop
```

Stop the demo:
```bash
docker compose -p atlas-demo -f compose.demo.yml stop
```

Stop both:
```bash
docker compose -p atlas-demo -f compose.demo.yml stop && docker compose -p city-pulse -f compose.yaml stop
```

[Full live demo guide, limits and explicit reset](docs/live-demo.md).
The older `atlas-viva` lab is not needed for these tests.

## Pipeline health

Choose a private Grafana password in the root `.env` before first startup.
Keep existing settings. See [.env.example](.env.example) for variable names.
Run `docker compose up -d --build --scale worker=4` for normal operation.
This connects workers to the project queue. The separate [viva lab](docs/viva-guide.md)
is the safe place to test failures. It uses its own volumes, ports and synthetic inputs.

| Open locally | Purpose |
|---|---|
| [Grafana](http://localhost:3000) | Sign in as admin with GF_SECURITY_ADMIN_PASSWORD. At a glance opens first. |
| [Prometheus](http://localhost:9090) | Inspect targets and queries |
| [Pushgateway](http://localhost:9091) | Inspect last job reports |
| [RabbitMQ](http://localhost:15672) | Sign in as atlas with ATLAS_PASSWORD |
| [Claims](http://localhost:8080) | Use the Pipeline health link |

In Codespaces forward these ports privately. Keep Pushgateway private since it accepts writes.
After a collection and rebuild, run `python3 scripts/check_monitoring.py`.
Use `--workers 1` for a one-worker stack. See [monitoring](docs/monitoring.md)
for metric definitions, alerts and optional container charts.

## Overview

One scheduled collector saves untouched HTTP responses and CSV files.
RabbitMQ distributes batch references to workers, which validate and
transform the files and commit results to PostgreSQL.

[Claims dashboard](#claims-dashboard) · [Ingestion](#ingestion) · [Worker](#worker) · [Scaling and recovery](#scaling-and-recovery) · [Evidence contract](#evidence-contract) · [Project history](#project-history)

Use Docker with Linux containers and the Compose plugin. The Dockerfile
uses [requirements.txt](requirements.txt) for all Python dependencies,
including pytest. No host Python environment is required. Start with the
[isolated checks](#isolated-verification) to avoid processing queued data.
Only run the collection and worker commands when ready to use live inputs.

## Where to start in atlas/

| Folder | Responsibility | Read first |
|---|---|---|
| [ingestion](atlas/ingestion/) | Save raw bytes and publish a batch reference | [ingest.py](atlas/ingestion/ingest.py) |
| [workers](atlas/workers/) | Consume a message, validate and clean data, commit to PostgreSQL | [consumer.py](atlas/workers/consumer.py), [store.py](atlas/workers/store.py), [clean.py](atlas/workers/clean.py) |
| [aggregation](atlas/aggregation/) | Select models and build claims from assessments | [claims.py](atlas/aggregation/claims.py) |
| [dashboard](atlas/dashboard/) | Serve the API and send WebSocket updates | [dashboard.py](atlas/dashboard/dashboard.py) |

[common.py](atlas/common.py) contains shared paths, timestamps and checksums.
Use the Compose service names as before. Direct Python commands now include
the folder name, for example `python -m atlas.workers.consumer`.

## Claims dashboard

Use a recent Docker Compose with optional raw env files (2.30+). Configure
ATLAS_PASSWORD and PGPASSWORD in the root private .env as described below.
Use the startup command above to rebuild both collector images and consumers.
Workers apply pending SQL migrations automatically. Opening the dashboard never
triggers ingestion. The claim scheduler checks
for completed batches every 20 seconds and refreshes at least hourly.
For host scheduling instead, stop claim-scheduler and use
[the minute-27 fragment](cron/atlas-claims.crontab) with your checkout
path. An advisory lock prevents concurrent rebuilds. Run migrations
automatically by starting the application. No standalone migration tooling is required.

Open [the dashboard](http://localhost:8080) or forward private port 8080
in Codespaces. GET /api/claims returns the grouped snapshot, supporting
records, other versions, community topics and last run. /ws sends a
refresh event after commit. Choose a score, date or count to inspect
the contributing evidence. The API is intended for local access.

Fields marked **Results** have at least one qualifying model. The API also
returns `community[field]` with up to four GitHub links and four Hacker News
links per field. Searches are grouped by query when available. These links
never count as evaluations. Math reasoning includes FrontierMath, GSM8K,
AIME and Math Level 5 from the existing Epoch download. Web and game searches
can return projects even when no eligible benchmark is available.

### Claim selection

Edit [config/models.yaml](config/models.yaml) to change the five featured
families, companies, aliases, version captures, variants or min_evidence.
Use a numeric version capture and up to five families. Rebuild the claims
images after config edits. Domain labels and keywords come from
[config/domains.yaml](config/domains.yaml). Existing rule assignments
take precedence. Missing labels stay unknown unless resolved by a helper.

Each domain and family gets the highest numeric version with at least two
distinct supporting records by default. Ties prefer more evidence then a
stable version label. Unqualified families with evidence retain a withheld
claim for the newest candidate. Families awaiting evidence share a single summary.
Stored alternatives stay available in the evidence drawer. Only vendor and
independent assessments contribute. Community topics count distinct records.

Best means highest documented value within the exact benchmark, metric
and reporting tier. Missing metric or benchmark labels prevent comparisons.
Gaps subtract independent best from vendor best. Changes subtract the
earliest dated result from the latest within one tier, with assessment ID
breaking same-time ties. No unit conversion or averaging is applied.
Assessment versions of one record can provide trend points but contribute
only once to the evidence threshold. Historical benchmark labels come from
the record's current metadata. Keep metric definitions and units consistent.
No vendor rows are synthesized when the ingestor supplies none.

### Optional Gemini helpers

AI is disabled by default. Keep the existing AI_API_KEY entry in the
gitignored atlas/.env with owner-only access. Only the two aggregation
services load it. Use an unquoted value for raw env-file loading.
Set ATLAS_AI=true in the root .env to opt in, then recreate claim-scheduler
or run the manual job. Set ATLAS_AI=false to return to rules and templates.
Avoid printing resolved Compose configuration or environment variables.
No key is required to run the tests or dashboard.

With AI enabled, one bounded batch of unmatched model strings and one
of unlabeled record snippets can leave the host per run. Only computed
facts go to sentence generation. A restricted sentence grammar rejects
new numbers and unsupported claims. Helper settings include model fallback,
backoff, call spacing, a database daily budget, per-run circuit breaker,
cache keys and prompt_version. Change prompt_version after changing prompts.
An unavailable helper falls back to deterministic matching and templates.
Set PUSHGATEWAY_URL to an existing gateway to push job duration, last run,
written count and failure indicator. PostgreSQL claim_runs retains run history
even without a gateway. A database outage can only be reported outside the DB.

### Claims tests

Run `sh scripts/test_postgres.sh` after pulling the two images listed in
[isolated verification](#isolated-verification). It builds the test image
and uses disposable PostgreSQL and RabbitMQ with no external network or
project .env mounts. Gemini calls are mocked. Tests include rule priority,
version selection, score separation, replay, claim evidence, REST and
WebSocket refresh. The offline tests alone can be run with
`docker compose --profile test run --build --rm --no-deps worker-test`.

## Ingestion

The manual `ingest` service runs once and exits. The scheduler calls the same collector functions. It has no worker, database, preview,
or normalization step. Workers handle transformations separately.

### Docker setup

Run from the repository root. Create an ignored .env file with
`ATLAS_PASSWORD` set to a long random alphanumeric value (used in an AMQP
URL). Keep this value stable for the initialized RabbitMQ volume. Optional
settings are `GITHUB_TOKEN` for api.github.com only and `ATLAS_QUEUE`
(default `atlas.batches`). Only the broker management UI is bound to host loopback (15672).

Validate without fetching images using
`docker compose --profile test config --quiet`. Initial provisioning below
requires permission to fetch missing images and Python dependencies.
The tests use mocked HTTP and AMQP and run with networking disabled.

```sh
mkdir -p data/inbox data/staging
docker compose --profile test build ingest ingest-test
docker compose --profile test run --rm --no-deps --pull never ingest-test
docker compose up -d --wait rabbitmq
docker compose run --rm --no-deps --pull never ingest
```

### Automatic source schedules

```mermaid
flowchart LR
  A[APIs and CSV inbox] --> S[Compose ingestion scheduler]
  S --> I[Collector]
  I --> R[Raw staging and manifests]
  R -->|confirmed publication| Q[RabbitMQ]
  Q --> W[Workers]
  R -->|read only| W
  W --> P[(PostgreSQL)]
  P --> C[Claim scheduler]
  C --> P
  P --> D[Dashboard]
  S -->|status files| D
  S -->|status files| E[State exporter]
  P --> E --> M[Prometheus] --> G[Grafana]
```

| Source selector | Interval | Default seconds |
|---|---:|---:|
| inbox | 5 min | 300 |
| hn, github | 10 min each | 600 |
| huggingface | 30 min | 1800 |
| stackexchange | 1 hour | 3600 |
| arxiv, swebench, aider | 6 hours each | 21600 |
| epoch | 24 hours | 86400 |

Each enabled source checks on startup (subject to provider cooldown), then waits
its own interval after completion. Override [defaults](config/sources.yaml) in
`.env`, e.g. `ATLAS_INTERVAL_HN=900`, or use 0 to disable automatic checks.
See [.env.example](.env.example). Recreate the scheduler after changes.
No Docker socket or host scheduler is needed. Do not run the old cron job in parallel.

```sh
docker compose up -d --build ingestion-scheduler
docker compose run --rm ingest python -m atlas.ingestion.ingest --source huggingface
docker compose run --rm ingest   # legacy mixed batch: original feeds + inbox
```

- [Hub models](https://huggingface.co/docs/huggingface_hub/en/package_reference/hf_api):
  trending coder models, creation date, license and adoption signals, not scores.
  Optional `HF_TOKEN`; [limits](https://huggingface.co/docs/hub/en/rate-limits) depend on account and IP.
- [Stack Overflow search](https://api.stackexchange.com/docs/search): recent questions matching
  any configured tag. Optional `STACK_EXCHANGE_KEY`. Respect [backoff](https://api.stackexchange.com/docs/throttle),
  a 60-second minimum and a conservative 24-hour pause on zero quota.
- [arXiv Atom search](https://info.arxiv.org/help/api/user-manual.html): one public request,
  no key, at least four seconds apart on shared staging per [usage policy](https://info.arxiv.org/help/api/tou.html).
  Coordinate any other clients sharing the same IP. Authors and abstracts are independent
  references, not verified results. None of these three feeds creates assessments.

The app refreshes every 30 seconds. Last checked includes failures; last changed
means a changed capture reached RabbitMQ, not that a claim was approved.
Record counts are current unique database rows. See [monitoring](docs/monitoring.md).

**Older source-schedule lab (atlas-viva, not the continuous live demo)** (separate volumes, synthetic responses, no live API calls):

```sh
scripts/demo/stack --profile schedule-demo up -d --build --scale worker=4
scripts/demo/stack --profile schedule-demo logs -f ingestion-scheduler
# Simulate a provider failure; repeat without ATLAS_DEMO_FAIL to recover:
ATLAS_DEMO_FAIL=stackexchange scripts/demo/stack --profile schedule-demo up -d --no-deps ingestion-scheduler
scripts/demo/stack --profile schedule-demo up -d --no-deps ingestion-scheduler
python3 scripts/check_monitoring.py --url http://localhost:19090
scripts/demo/stack --profile schedule-demo stop
```

Open app 18080 and Grafana 13000. Hub, Stack Overflow and arXiv alternate
new and repeated fixtures every 60, 90 and 120 seconds respectively. For queue
recovery use `scripts/demo/stack stop worker`, wait for a changed capture,
then `scripts/demo/stack start worker`. Run `sh scripts/test_postgres.sh` for
the isolated parser, scheduler, broker and database suite.

### Inputs and storage

Across separate checks the original sources request 20 SWE-bench stories by date from HN Algolia,
Firebase topstories and its first three items, 20 llm-agent repositories
sorted by stars, the GitHub SWE-bench verified directory, Aider's raw
polyglot leaderboard, and Epoch's benchmark_data.zip. Limits and URLs
live in atlas/ingestion/ingest.py. HN and GitHub also request up to
10 Hacker News stories and 10 recently updated GitHub repositories per field
for web development, game development and math reasoning. Edit
[discovery.yaml](config/discovery.yaml) to tune these searches. The six requests
use the existing HTTP failure policy and are grouped by provider. Update workers
before rebuilding the scheduled collector so the new filenames are recognized.
Collectors inspect routing IDs, provider control fields and change fingerprints. HTTP bodies
are saved without content decoding, including the unopened ZIP. The client
requests identity encoding. Each GET has 5 s connect and 60 s read inactivity
timeouts. There is no pagination, redirect following or immediate retry.

Compose creates missing bind directories on first run. The setup command
above creates them ahead of time under the host user's ownership.
Finish CSV writes outside data/inbox and rename into it atomically on the
same filesystem. The read-only scan takes regular top-level .csv files
(case insensitive), skipping symlinks. A filename and SHA-256 pair already
in a confirmed manifest is skipped. A renamed copy or changed bytes count
as new. Rows are never inspected. The inbox is left intact.

Mount data/staging read-only in workers. Each UUID directory holds payloads
and an atomically published manifest.json with relative filenames, SHA-256
checksums, byte counts, UTC timestamps, URLs and HTTP metadata or inbox
names. An example persistent JSON message on the durable queue is

```json
{"batch_id":"0123456789abcdef0123456789abcdef","manifest":"0123456789abcdef0123456789abcdef/manifest.json"}
```

Resolve the manifest against the staging root and payloads against its
directory. Workers can read immediately upon receipt. RabbitMQ state lives
in the broker volume. Keep staging and confirmed manifests across runs.
Use a local filesystem supporting flock, fsync and atomic rename. Size
storage for repeated snapshots and memory for the largest individual body.
The scan reads historical manifests each run.

### Failure and replay

A scheduler lock and per-source locks prevent overlapping runs on shared staging.
Independent loops back off exponentially from 10 seconds, bounded by the interval
and 2,560 seconds, with provider pauses taking priority. SIGTERM stops new checks
and lets active checks finish within the Compose grace period. Persistent state
in data/staging/.schedule tracks pending publications and previous fingerprints.
Identical checks publish nothing. The daily retention pass deletes only marked,
unpublished unchanged copies after ATLAS_UNCHANGED_DAYS (7; 0 disables).
Published, pending and failed batches are retained for replay; plan disk capacity.
Workers compare normalized content hashes and enforce unique source IDs.

For the manual one-shot collector: HTTP status other than 200
retains the body and http-error.json. Collection failures exit nonzero
without publishing. Directories without a manifest are incomplete and
retained for diagnosis. The next invocation starts fresh in a new directory.

A complete manifest is a pending publication until confirmed.json exists.
Each invocation publishes once, using mandatory routing, persistent delivery
and RabbitMQ publisher confirms. A broker error exits nonzero. The next
invocation retries the pending batch and exits without fetching new data.
Delivery is **at least once**. If confirmation or its local marker is lost,
RabbitMQ may receive the same message again. Workers should make processing
idempotent by batch_id (also the AMQP message_id) and acknowledge after
durable processing. See the [PostgreSQL worker](#worker) for consumption and recovery.

## Worker

The production service runs `atlas.workers.consumer` from Dockerfile.worker.
It uses only local staging, RabbitMQ and PostgreSQL.

### Start and scale

Use Docker Compose on Linux with the existing ATLAS_PASSWORD and a
separate strong PGPASSWORD in the private .env before first start.
PGDATABASE and PGUSER default to atlas. Keep the initialized database
credentials stable. No database ports are published. The PostgreSQL
volume is pgdata. Standalone consumers accept DATABASE_URL or libpq PG*
settings plus AMQP_URL and optional ATLAS_QUEUE (default atlas.batches).

The commands below consume queued work. Pick the desired replica count.
Unqualified Compose startup runs four workers, PostgreSQL and RabbitMQ.
The one-shot ingest service has an explicit profile so worker startup
does not collect live data. Existing commands targeting ingest by name
still work.

```sh
docker compose build worker
docker compose up -d --scale worker=1
docker compose up -d --scale worker=4
docker compose logs -f worker
docker compose stop worker
```

Each replica takes one delivery at a time. The first database connection
for a delivery applies outstanding numbered SQL migrations under an
advisory lock. A session lock serializes duplicate deliveries of the same
batch. The database stores the manifest path and its SHA-256 in batches,
with per-payload checksums and filenames in batch_files. Staging is read-only.

### Results and recovery

Input mappings, validation limits and domain keywords are in config/.
A single unambiguous keyword group sets the domain. Inbox CSV requires
source_id, title and source_url. Optional columns are listed under inbox,
assessment and counts in worker.yaml. UTF-8 CSV headers must be unique.
Dates with no timezone are treated as UTC. Scores retain source units.
Autonomy requires both documented counts and a positive denominator.

Community stories, ranks and repositories only create records. Metrics
and source-specific fields are in records.details. Missing README text,
release counts and submission metadata cannot be fetched by the worker.
GitHub descriptions can supply plain text. Directory names never imply
a model, date or score. Epoch uses member name plus row ID and honors
the staged README license when a row omits it. Without a stable ID, a
hash of the model and configured identity fields distinguishes entries.
Rows with identical identity fields share one key. Epoch metadata tables
produce reference records only. Metric names are preserved in details.

The first valid occurrence per source and ID wins inside a batch.
An older snapshot cannot overwrite a newer record. For eligible records
a change from the latest assessment creates a version. Processing errors
for rejected rows, valid records, assessments and done status commit
together. Completed deliveries are acknowledged without rewriting data.
No trending data is populated.

## Scaling and recovery

#### Recovery runbook

Check worker logs and processing_errors for rejected rows or failed
attempts. Database outages keep the delivery outstanding during backoff.
A disconnected worker releases outstanding work for redelivery. SIGTERM
allows current work to finish within the Compose grace period.

A failed batch is negatively acknowledged and requeued on the existing
durable queue. On attempt three, the worker commits failed status and
publishes the original body to the durable queue with suffix `.dead`.
It waits for publisher confirmation before rejecting the original without
requeue. Invalid envelopes with no usable identity go directly there.
A crash between confirmation and rejection can duplicate a dead letter.
Keep the original files and volumes. Investigate and restore trustworthy
inputs before manually resetting a failed batch and republishing its
original envelope.

### Isolated verification

```sh
docker compose --profile test build worker-test
docker compose --profile test run --rm --no-deps worker-test
docker pull postgres:16-alpine
docker pull rabbitmq:4-alpine
sh scripts/test_postgres.sh
```

The first test run skips external integration fixtures. The shell wrapper
uses a disposable loopback-only Docker network namespace with no host
mounts, ports or project credentials. It tests actual commit, rollback,
duplicate delivery, concurrent consumers, worker death before ACK and
dead-letter routing.

Run `sh scripts/test_scale.sh` for the 50-batch comparison with one and
four production workers and a crash-before-ack recovery check. It uses
disposable PostgreSQL and RabbitMQ containers.

## Evidence contract

The canonical record is defined by [evidence_schema.py](scripts/evidence_schema.py)
and exported as [evidence.schema.json](scripts/evidence.schema.json). It uses Pydantic
2. The contract is intentionally a record of **source-attributed evidence**,
not a scorecard or an assertion that a capability was independently proved.

### Fields

| Field | Required? | Meaning |
|---|---:|---|
| `schema_version` | yes | Contract version, currently `1.0`. |
| `source` | yes | Source family, such as `github`, `hacker_news`, or `hacker_news_comment`. |
| `source_id` | yes | Stable ID supplied by that source, normalized to a string. |
| `title` | yes | Cleaned source title. |
| `source_url` | yes | Direct attribution URL. Extracted claims cannot exist without it. |
| `published_at` | no | Source timestamp in UTC when supplied. |
| `collected_at` | yes | Time our collector obtained the source response, in UTC. |
| `project_url` | no | Explicit project link, otherwise `null`; never inferred from a similar name. |
| `domain` | yes | Bounded software domain label used for organization. |
| `company` | no | Named company only when the source supplies it; otherwise `null`. |
| `model_version` | no | Model/version only when explicitly stated; otherwise `null`. |
| `reported_outcome` | no | Cleaned source-reported outcome, not our verification. |
| `human_assistance` | no | Explicitly reported assistance, or `unknown`; silence is not evidence of autonomy. |
| `evidence_excerpt` | no | Safe cleaned excerpt from source text, or `null`. |
| `evidence_status` | yes | One of the review states below. |
| `limitations` | yes | Known uncertainty or scope limitation. |
| `extraction_version` | yes | Version of the normalization/extraction logic. |

Unknown facts use JSON `null`; `human_assistance` uses the explicit string
`unknown` because it is a categorical absence-of-evidence value. No autonomy
percentage, growth curve, historical value, model identity, or human-effort
claim is invented. Future numeric metrics require documented measurements and
will need a separately versioned measurement contract.

### Review statuses

- `unreviewed`: discovered or extracted, but not yet assessed.
- `author_reported`: the source text reports the claim, without independent verification.
- `supporting_artifacts_available`: a reviewer found artifacts that support review, but this still is not reproduction.
- `independently_reproduced`: a human has reproduced the result under documented conditions. The validator never assigns this automatically.

A repository link alone does not prove the claimed outcome. GitHub search and
HN search are discovery mechanisms; source records remain separate even when
they describe the same project. Records can be related through an explicit
`project_url`, but they are deduplicated only by `(source, source_id)`.

### Validation behavior

Workers clean text, validate attribution and timestamps, and deduplicate
evidence within each batch by source and source ID. Schema rejections are
saved alongside accepted rows. See [results and recovery](#results-and-recovery)
for the other output types and batch-level failures.

## Project history

These archived notes preserve the earlier proposals, sample collection
and showcase work. Their commands, file paths and status reports describe
retired versions. Use the sections above to operate the current system.

<details>
<summary>Historical README.md</summary>

````markdown
# City Pulse

## Capability Atlas — Phase 1: fetch and preview

From the repository root, activate the project environment and install the Python dependencies:

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Run Layer 1 sequentially (the pauses also separate the commands):

```sh
python -m atlas.fetch vendor --one-at-a-time
sleep 3
python -m atlas.fetch swebench
sleep 3
python -m atlas.fetch epoch
```

In separate terminals you can concurrently run `python -m atlas.fetch hn` and
`python -m atlas.fetch github`. GitHub uses the environment variable
`GITHUB_TOKEN` if configured; public access otherwise has a lower rate limit.
Adjust topics, thresholds, sample sizes and delays in [fetch.yaml](config/fetch.yaml).
Vendor fetches are restricted to [these exact URLs](config/vendor_sources.yaml).
Changed responses produce timestamped raw files; unchanged responses reuse
their checksum and raw file. Release counts cover public releases, not tags;
incomplete pagination yields null, never a partial count.

```sh
python -m atlas.extract_vendor  # optional; no call without AI_API_KEY
python -m atlas.build_preview   # offline; no credentials needed
```

Double-click [the preview](data/capability_atlas/preview.html). Its 20 records
are embedded and also saved as [JSON](data/preview/top20.json). Filters narrow
the overall top 20; they do not promote a lower-ranked record. Benchmark scores
are reported results, not independent reproductions. Epoch's Aider CSV is an
external-run research snapshot, not a live feed. Extraction only checks that
the quoted text and score occur in the source; a human must verify attribution.
The earlier web showcase remains reproducible using [its reviewed data](showcase/reviewed.json).

A university project for Programming for AI.

## Objective
Collect city data from multiple sources, process it reliably,
store the results, and display them on a live dashboard.

## Main learning goals
- Scalability: distribute work across multiple workers.
- Observability: monitor the pipeline and make failures visible.
- Fault tolerance: recover from failures without losing or duplicating records.

## Participation
Solo project with instructor approval.

## Current status
Step 1 feasibility is complete: a small public GitHub/Hacker News collector
preserves raw responses, creates reported candidate evidence records, and
generates a local preview. The Docker/queue/database/dashboard pipeline is
still planned and has not started.

See [docs/step1_report.md](docs/step1_report.md) for the exact commands and
limitations, and [docs/data-contract.md](docs/data-contract.md) for the
validated record format. Step 2 is complete; repository/container preparation
is next. The earlier weather exercises are preserved.
````

</details>

<details>
<summary>Historical docs/proposal.md</summary>

````markdown
# City Pulse — Proposal Draft

## Participation
Solo project with instructor approval.

## Objective
Build a pipeline that collects city data, preserves raw inputs,
processes them reliably, and displays stored results on a live dashboard.

## Initial scope
Begin with Lahore, Pakistan.

Collect weather and air-quality data for this city.
Keep the city configurable so additional cities can be added later.

Final data sources are still to be selected.

## Planned inputs
- One weather API.
- One air-quality API.
- One CSV/file source.

## Planned pipeline
Scheduled collection → raw staging → RabbitMQ →
identical workers → PostgreSQL → WebSocket dashboard.

## Monitoring
Use Prometheus and Grafana to show pipeline health and failures.

## Planned demonstrations
- Compare 50 batches using one worker and four workers.
- Recover from a worker crash.
- Replay saved input without creating duplicate records.
- Recover from a temporary database outage.
- Show failed-message handling and monitoring alerts.

## Status
Planning only. No pipeline components have been implemented or tested.
## Responsibilities and work order

I will complete the project individually, with instructor approval.

1. Select data sources and inspect sample responses.
2. Build scheduled collection and preserve untouched raw inputs.
3. Connect RabbitMQ, workers, and PostgreSQL.
4. Implement validation, duplicate prevention, and failure recovery.
5. Build the dashboard with WebSocket updates.
6. Configure Prometheus and Grafana monitoring.
7. Run scaling and failure demonstrations.
8. Document startup instructions and results.
````

</details>

<details>
<summary>Historical docs/progress.md</summary>

````markdown
# Progress — 5 November 2026

## Completed and checked
- Fetched Lahore weather using fetch_weather.py.
- Preserved the response in a timestamped raw JSON file.
- Read the latest saved file using read_weather.py.
- Checked numeric measurements, humidity bounds, and nonnegative wind.
- Observed "Validation passed."

## Capability Atlas Step 1 completed
- Added a standard-library collector for GitHub REST, Hacker News Algolia search, and official Hacker News story/comment items.
- Preserved raw response bytes with endpoint, status, collection time, and SHA-256 manifest entries.
- Generated cleaned JSON, CSV, and escaped local HTML preview; unknown facts remain null or `unknown`.
- Verified JSON parsing, raw checksums, and unique source IDs.

## Next session
- Run the existing weather scripts again if needed.
- Test that validation rejects deliberately invalid test data.
- Check Docker availability in Codespaces.
- Package and run the reader in one Docker container.
- Then introduce RabbitMQ and PostgreSQL incrementally.

## Capability Atlas not implemented yet
Scheduling, containers, queues, database storage, multiple workers,
dashboard, and monitoring.

## Capability Atlas Step 2 completed
- Added a Pydantic evidence contract and machine-readable JSON Schema.
- Normalized the saved Step 1 sample with explicit review statuses, unknown values, stable source IDs, and source attribution.
- Added quarantine handling, duplicate tests, malformed-input tests, and a validated local preview.
- Used the existing `.venv`; recorded runtime and test dependencies without installing new packages.
## Docker milestone completed
- Built the city-pulse-reader image.
- Ran read_weather.py inside a container.
- Mounted raw weather files as read-only.
- Confirmed validation passed and weather values displayed.
- Next: test invalid input, then containerize the collector.
````

</details>

<details>
<summary>Historical docs/step1_report.md</summary>

````markdown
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
````

</details>

<details>
<summary>Historical docs/data-contract.md</summary>

````markdown
## Validation behavior

`normalize_capability_evidence.py` reads the saved Step 1 JSON, cleans HTML
text, canonicalizes IDs/timestamps/URLs, validates every field, and writes
validated output. Missing identifiers, malformed timestamps, invalid URLs, and
other invalid records go to `quarantine.json` with their original record and a
reason. Duplicate stable IDs are counted and skipped after the first record.
Untouched API bytes in `data/capability_atlas/raw/` are never rewritten.

A real normalized example is in `data/capability_atlas/validated_evidence.json`:
it retains a GitHub description as `author_reported`, leaves model and human
involvement unknown, and keeps the GitHub URL as attribution.

## Manual link review

The local `preview.html` also derives a link inventory from explicit URLs in
`source_url`, `project_url`, and collected source text. It displays separate
`Original source`, `Repository`, `Live site`, and `Demo` columns. A link is
never invented from a repository name or domain guess. A demo/evaluation link
is kept separate from a live-site link when the source text or URL provides
that explicit context. The normalizer checks at most 30 unique URLs, using one
HEAD request and a bounded one-byte GET fallback only when HEAD is unsupported.
Failures are reported as `Could not verify`, not as proof that a URL is broken.
````

</details>

<details>
<summary>Historical showcase/methodology.md</summary>

````markdown
# Web development showcase

Codex-assisted research sample, manually curated during development.

On 2026-12-06 we searched for first-person ChatGPT game builds, Show HN Claude Code web apps and published Claude, Codex and Gemini HTML-tool development logs. We followed author links to public pages, GitHub files and conversations. We reviewed nine shortlisted projects, not every search hit. Six met the criteria: a specific web application, dated first-person attribution to an in-scope tool, and a linked implementation or demo. Three versions of one converter count once. Project dates are account publication dates, not today's deployment or model availability.

### Rejection log

| Candidate | Reason |
|---|---|
| [Pancaik](https://news.ycombinator.com/item?id=34897641) | A builder for other people's apps; the post does not document AI implementing the builder. |
| [Marvin](https://news.ycombinator.com/item?id=35496558) | Terminal chat interface, not web development; GPT powers the bots. |
| [Missile Command](https://missile-command-game.centminmod.com/) | The [author's account](https://news.ycombinator.com/item?id=43608377) describes Gemini and Claude, but the game's own credits also name out-of-scope assistants. Excluded rather than omit contributors. |

### Reading the evidence

Short source extracts are retained separately in [sources](sources/extracts.json); [reviewed.json](reviewed.json) contains interpretations. “Deployed demo” means publicly shared at publication, not a service guarantee. Four projects come from one developer; these are convenience examples, not independent trials or company rankings. Missing URLs mean none identified in reviewed material. No external app was run or visually tested. No logins or form submissions. Only link reachability was checked, with one anonymous HEAD per distinct reviewed URL, a five-second timeout and no redirect following.

Run `python scripts/build_showcase.py` for offline rendering; add `--check-links` to refresh the HTTP observations. The earlier collector and normalizer now write separate Step 1 and Step 2 previews. This manual research does not establish that automated workers can perform the same review.
````

</details>
