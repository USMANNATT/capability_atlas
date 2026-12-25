# City Pulse · Capability Atlas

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
| [offline](atlas/offline/) | Run the older file-based examples used in notebooks | [worker.py](atlas/offline/worker.py) |

[common.py](atlas/common.py) contains shared paths, timestamps and checksums.
Use the Compose service names as before. Direct Python commands now include
the folder name, for example `python -m atlas.workers.consumer`.

## Claims dashboard

Use a recent Docker Compose with optional raw env files (2.30+). Configure
ATLAS_PASSWORD and PGPASSWORD in the root private .env as described below.
The default stack starts the broker, database, workers, claim scheduler and
dashboard. It consumes queued data. Run the ingestion command only when
you want a fresh collection.

```sh
docker compose --profile jobs build
docker compose up -d
docker compose run --rm ingest
docker compose run --rm --no-deps aggregate
```

Wait for the worker's done log before a manual rebuild. The scheduler checks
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
claim for the newest candidate. Empty families only get a placeholder.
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

The Compose service runs once and exits. It has no worker, database, preview,
or normalization step. Workers handle transformations separately.

### Docker setup

Run from the repository root. Create an ignored .env file with
`ATLAS_PASSWORD` set to a long random alphanumeric value (used in an AMQP
URL). Keep this value stable for the initialized RabbitMQ volume. Optional
settings are `GITHUB_TOKEN` for api.github.com only and `ATLAS_QUEUE`
(default `atlas.batches`). No broker ports are published to the host.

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

### Hourly API refresh

[The user crontab fragment](cron/atlas-ingest.crontab) schedules one
batch at minute 17 of every hour in the cron host's time zone. This keeps
HN and GitHub reasonably current with 24 scheduled runs per day. Each
fresh batch also captures Aider and Epoch and scans the CSV inbox.

1. Complete Docker setup first. Keep RabbitMQ running and use a host with
   an active cron daemon. The cron account needs Docker access and read
   access to the checkout and its .env file.
2. From the checkout, run `pwd -P` and `command -v docker`. Check the two
   absolute paths in the fragment against those results. Keep credentials
   in .env so they stay out of the crontab.
3. When ready to enable scheduling, use `crontab -e` as that account and
   append the single schedule line with the host paths adjusted. Preserve
   existing entries. This is a user crontab, so omit a username field.
4. Check `crontab -l` for one copy. Monitor cron output via host mail or
   logging and look for new confirmed.json files under data/staging.
   To disable scheduling, remove only that line with `crontab -e`.

The job uses the local image, skips dependency startup and removes the
one-shot container on exit. A busy staging lock fails the overlapping run.
A pending batch takes priority over fresh API calls at the next tick.

### Inputs and storage

Each fresh batch requests 20 SWE-bench stories by date from HN Algolia,
Firebase topstories and its first three items, 20 llm-agent repositories
sorted by stars, the GitHub SWE-bench verified directory, Aider's raw
polyglot leaderboard, and Epoch's benchmark_data.zip. Limits and URLs
live in atlas/ingestion/ingest.py. Only Firebase routing IDs are parsed. HTTP bodies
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

Overlapping runs fail the nonblocking lock. HTTP status other than 200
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
It uses only local staging, RabbitMQ and PostgreSQL. The older JSONL
examples in the notebooks use a separate offline path and do not update
the database.

### Start and scale

Use Docker Compose on Linux with the existing ATLAS_PASSWORD and a
separate strong PGPASSWORD in the private .env before first start.
PGDATABASE and PGUSER default to atlas. Keep the initialized database
credentials stable. No database ports are published. The PostgreSQL
volume is pgdata. Standalone consumers accept DATABASE_URL or libpq PG*
settings plus AMQP_URL and optional ATLAS_QUEUE (default atlas.batches).

The commands below consume queued work. Pick the desired replica count.
Unqualified Compose startup runs three workers, PostgreSQL and RabbitMQ.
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
original envelope. The old JSONL replay command does not retry DB work.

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

<details>
<summary>Earlier file-only worker design and benchmark (historical)</summary>

````markdown
## Worker

The optional Compose service `worker` handles batches from the [ingestor](#ingestion).
It shares the broker and queue settings, reads data/staging read-only and
writes data/normalized/batches. The default Compose profile and hourly
ingestion command do not start consumers. No new packages are required.

### Offline tests

With Docker Compose and the existing project .env, run from the repository root

```sh
docker compose --profile test build worker-test
docker compose --profile test run --rm --no-deps --pull never worker-test
```

This test service runs ingestion and worker tests with networking disabled,
synthetic inputs, a mocked AMQP channel and no host data mounts.

### Operation

Only start workers when ready to consume queued batches. For example,
with the existing broker healthy and the staging mount available, run

```sh
docker compose --profile workers build worker
docker compose --profile workers up -d --no-deps --scale worker=2 worker
docker compose --profile workers logs worker
docker compose --profile workers stop worker
```

Use a shared Linux filesystem supporting hard links and directory fsync.
Workers compete for deliveries with prefetch one. Keep all replicas on
the same staging and output storage. Docker retries failed workers up to
five times under the service restart policy. Investigate recurring failures
before restarting, particularly missing mounts, missing files and disk space.

### Results and recovery

The AMQP message ID must match the lowercase UUID hex batch ID. The worker
checks the relative manifest path, batch identity, payload names, byte
lengths and SHA-256 hashes. It does not require confirmed.json because
delivery can precede that marker. It writes one immutable UUID.jsonl per
batch. The first line identifies the batch and manifest hash. Following
lines contain kind, staged path and record.

* GitHub and HN discovery items use the evidence contract, with duplicates
  removed within a batch by source and source ID. Schema rejections are
  retained as rejected rows. Top-story rankings are separate.
* Verified submissions and Aider entries retain source fields. Epoch CSV
  members are streamed without extracting paths to disk, with a combined
  128 MiB expanded CSV limit. Inbox and Epoch CSVs require UTF-8, unique
  nonempty headers and consistent widths. Values remain strings.
* Invalid messages, checksum failures and unsupported structures produce
  failed-<delivery SHA-256>.json reports containing the original delivery
  in base64 and an error. Inspect these files before manually replaying
  corrected inputs. Treat reports as private. A malformed payload can
  quarantine its entire batch. Raw staging stays unchanged.

Acknowledgement follows durable output or durable quarantine. A crash
before acknowledgement can cause redelivery. Atomic hard-link creation
prevents competing writers from overwriting a completed result. Replay
checks the stored manifest hash, so retain outputs. See the [scaling and recovery runbook](#scaling-and-recovery) for the 50-batch test,
automatic reconnects, missing input retries and offline replay.
Processing is per batch. PostgreSQL persistence and cross-batch uniqueness
remain future work.

## Scaling and recovery

### Isolated verification

From the repository root on Linux with Docker, a local official
`rabbitmq:4-alpine` image and the project build dependencies available, run

```sh
image=$(docker build -q -f Dockerfile.ingest --target worker-tests .)
docker run --rm --network none "$image"
sh scripts/test_scale.sh
```

The second command runs offline tests. The shell script starts a disposable
broker with networking disabled, then runs a test container sharing only
that network namespace. It uses the broker's built-in loopback access,
no host mounts, no published ports and no Compose environment. It removes
its broker and anonymous volume on exit. It never points at the project
broker. Use the shell wrapper for the integration test.

The script waits for all consumers, publishes 50 small synthetic batches
with confirms and measures time through visibility of all 50 output files
for one and four processes. It checks all batch IDs and row counts and
an empty queue after shutdown. It also kills a consumer between durable
commit and ACK, verifies requeue, then starts a replacement and checks
that replay leaves the original file intact. These timings include publish
and filesystem costs, exclude startup and shutdown, and use one host.
Repeat with representative batch sizes before selecting a production count.

### Operating an existing installation

The following commands are for an operator ready to process real queued
data. They assume an existing healthy RabbitMQ service, configured .env
and the same Compose project and host directories as the ingestor.
Keep the scheduled collector single-instance. Scale consumers only.

```sh
docker compose --profile workers build worker
docker compose --profile workers up -d --no-deps --scale worker=1 worker
docker compose --profile workers up -d --no-deps --scale worker=4 worker
docker compose --profile workers ps worker
docker compose exec -T rabbitmq rabbitmqctl -q list_queues name messages_ready messages_unacknowledged consumers
docker compose --profile workers logs --tail 30 worker
```

Use the same scale command with a lower number to shrink, or
`docker compose --profile workers stop worker` to stop all consumers.
Each replica owns at most one delivery. Four replicas help when multiple
batches are waiting. One hourly batch cannot be split across workers.
Scale up when ready counts keep growing and CPU, memory and disk allow.
Check that the consumer count matches the intended replica count.
Logs report delivery hashes, outcomes, elapsed milliseconds, redelivery
and reconnect delays. A retry delay is in seconds.

### Recovery runbook

* **Worker crash or scale-down.** SIGTERM requests shutdown after current work.
  Compose allows two minutes before forcing termination. When a connection
  closes, RabbitMQ can requeue unacknowledged work. A replacement sees a
  matching committed manifest hash and skips the duplicate. Check for
  restarted or exited containers with `docker compose --profile workers ps -a`.
  Reapply the desired scale command after correcting a persistent failure.
* **Broker unavailable.** Inspect broker health and Docker disk space.
  Restore the original broker with its existing volume and settings.
  Workers reconnect with randomized exponential backoff capped at 30 s.
  An unconfirmed staged manifest remains pending for the next scheduled
  ingestion. Never clear the queue or remove volumes as a recovery step.
* **Staging or output unavailable.** Check the read-only staging and writable
  output mounts, filesystem permissions and free space. I/O failures
  trigger requeue and connection backoff. If staging lacks the ingestor's
  .lock sentinel, a missing file is treated as an unavailable mount.
  With that sentinel present, individual missing inputs are retried after
  1, 2 and 4 seconds, then quarantined so later batches can proceed.
  Stop workers during a partial restore to avoid premature quarantine.
* **Quarantine.** Locate the failed delivery hash under
  data/normalized/batches. Inspect the private report and the original
  manifest. Restore missing bytes from a trusted backup matching the
  recorded hashes. Fix parser defects before retrying. For a known valid
  32-character lowercase batch ID, the following one-off command uses
  the worker image to reprocess the staged batch directly without pulling
  a queue message. Preserve the report as history. Never execute report contents.

```sh
docker compose --profile workers run --rm -T --no-deps worker python -m atlas.offline.replay BATCH_ID
```

### Limits

Delivery is at least once. All workers need a consistent shared filesystem
with hard links, atomic rename and directory fsync. The default bind mounts
support a single Docker host. A manifest match assumes the completed output
has remained immutable. Keep backups of raw staging, completed results
and broker state. A hard kill can leave orphaned temporary
filenames. Inspect them only after stopping all workers.
One broker and one disk remain failure points. No broker cluster, automatic
host failover, PostgreSQL transactions, cross-batch record uniqueness,
or database outage test is provided. Authentication and configuration
errors also back off and need operator intervention.

### Observed isolated runs

On this Codespace with the small synthetic fixture and disposable RabbitMQ,
the 50-batch wall times in seconds were

| Run | One worker | Four workers |
| --- | ---: | ---: |
| 1 | 0.546 | 0.237 |
| 2 | 0.455 | 0.327 |

Both runs passed the crash and recovery check. The variation illustrates
why these short tests establish functional scaling but cannot predict
throughput on real Epoch bundles.

````

</details>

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
