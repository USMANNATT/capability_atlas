# Capability Atlas — Live Demo

Use a terminal at the project root, Docker with Linux containers and Compose v2.30+.
The first build needs the same base images and Python packages as the main application.
No live provider account, API key, host cron, Docker socket mount or Python environment is needed.
Use the exact project name below, never the real project's name.

```sh
docker compose -p atlas-demo -f compose.demo.yml up -d --build
docker compose -p atlas-demo -f compose.demo.yml ps
docker compose -p atlas-demo -f compose.demo.yml images
```

Compose builds five application tags (including `atlas-demo-generator` and
`atlas-demo-worker`) from one shared [live-demo build target](../Dockerfile.worker).
These reuse the production dependencies, worker, schema and aggregation code.
Allow time for database initialization, RabbitMQ and Grafana startup. Wait at least
two scrapes and one completed batch before judging the graphs.

| Service | Demo URL | Main port |
|---|---|---|
| Grafana (anonymous viewer) | [Live Demo](http://localhost:33000/d/atlas-live-demo) | 3000 |
| Application | [Synthetic results](http://localhost:38080) | 8080 |
| RabbitMQ | [Queues](http://localhost:35672/#/queues) | 15672 |
| Prometheus | [Targets](http://localhost:39090/targets) | 9090 |

Forward ports **privately** in Codespaces. The demo broker uses the disposable
local-only account `synthetic` / `local-demo-only`, vhost `demo`. Never reuse these
public development defaults or expose the demo publicly. No database, worker or
Pushgateway ports are published. The old `atlas-viva` lab is a separate project;
it need not run for this demo.

## Isolation and flow

```mermaid
flowchart TB
  subgraph Real["Real Compose project"]
    A[Live sources] --> B[Real staging] --> C[Real RabbitMQ] --> D[Workers] --> E[PostgreSQL]
    E --> F[Claim scheduler and app]
    D --> G[Real Prometheus and Grafana]
  end
  subgraph Demo["atlas-demo · separate volumes and networks"]
    S[Synthetic generator] --> R[Raw files and SHA-256 manifest]
    R --> Q[synthetic.batches] --> W[Demo workers]
    R -->|read only| W
    W --> P[atlas_demo PostgreSQL]
    W -->|third failure| L[synthetic.batches.dead]
    P --> H[Demo claims and app]
    S --> J[Demo Pushgateway]
    J --> M[Demo Prometheus]
    W --> M
    Q --> M
    P --> T[State exporter] --> M
    S --> M --> U[Live Demo Grafana]
  end
```

The generator, workers, database and claim scheduler use an internal network.
Only browser-facing services also join a second project-specific bridge for loopback
port forwarding. Queue messages carry the same batch ID and manifest path as the real
system. A confirmed publisher writes the existing outbox marker. Pending publication
survives restart. Workers verify checksums, validate, commit, then acknowledge with
prefetch one. Duplicate deliveries are safe. Database outages delay settlement.
The demo never calls real providers or an AI helper. The two pipelines have separate
broker instances, users, project-scoped storage, IDs, claims, metrics and applications.
Every synthetic payload is marked; demo records start at ID 8,000,000,000,000.
The dashboard banner identifies the entire result set as synthetic, not real evidence.

## Viva walkthrough

The following shell function is just shorthand for the explicit Compose command.
For PowerShell use the full `docker compose -p atlas-demo -f compose.demo.yml`
prefix and run the control script via Bash or WSL.

```sh
atlas_demo_compose() { docker compose -p atlas-demo -f compose.demo.yml "$@"; }

# Normal: one mixed HN, GitHub, Hub and Aider batch about every ten seconds.
atlas_demo_compose logs -f generator worker  # Ctrl+C stops following logs only

# Failure: watch worker status turn OFFLINE, then see ready messages accumulate.
atlas_demo_compose stop worker
demo/control burst 30
# Wait for the backlog to appear. These commands restart existing replicas.
atlas_demo_compose start worker

# Scale under load. Compare the processing count and throughput, not just CPU.
atlas_demo_compose up -d --scale worker=1 worker
demo/control burst 100
atlas_demo_compose up -d --scale worker=4 worker
# Return to the default.
atlas_demo_compose up -d --scale worker=1 worker

# Issue individual commands once the previous request has been picked up.
demo/control invalid    # about 25% malformed rows in one batch
demo/control duplicate  # re-publish the last non-poison batch ID
demo/control poison     # one deliberately incorrect manifest checksum
atlas_demo_compose logs --tail 20 worker
atlas_demo_compose exec postgres psql -U synthetic -d atlas_demo -c 'SELECT stage,count(*) FROM processing_errors GROUP BY stage;'

# Database outage: deliveries remain unacknowledged; check database_retry logs.
atlas_demo_compose stop postgres
# Wait 20 seconds, then:
atlas_demo_compose start postgres
atlas_demo_compose logs --tail 12 worker
```

Invalid individual rows are logged and skipped. They do **not** dead-letter healthy
records. Only the poison batch should fail verification three times and enter the
dead-letter queue. The duplicate event writes zero rows; other scheduled batches
continue arriving. Scaling increases delivery capacity, not necessarily throughput
when PostgreSQL, CPU or storage is saturated. To compare speeds use equally sized
bursts with a backlog in both runs.

## Controls and limits

Pass overrides as shell environment variables before `docker compose` and rerun
`up -d`. Example: `DEMO_WORKERS=3 DEMO_INTERVAL=5 docker compose -p atlas-demo -f compose.demo.yml up -d`.

| Variable | Default | Meaning |
|---|---:|---|
| DEMO_INTERVAL | 10 | Seconds after a completed cycle, 1–3600 |
| DEMO_SEED | 42 | Repeats sizes and sampled values for the same sequence; IDs and timestamps stay unique |
| DEMO_WORKERS | 1 | Configured replicas and worker roster; use 1–32. CLI scaling overrides replicas for that invocation |
| DEMO_MAX_ROWS | 80 | Normal batch upper size, 4–500. Lower bound is half or four, whichever is larger |
| DEMO_BURST | 1 | Batches per cycle, 1–100. Manual burst uses 250–500 rows per batch |
| DEMO_INVALID_PERCENT | 0 | Per-row probability of an invalid input, 0–100 |
| DEMO_KEEP | 300 | Newest completed batches retained in staging and PostgreSQL, 1–20000 |
| DEMO_MAX_BATCHES | 500 | Extra staging slots above DEMO_KEEP, 1–20000 (no lifetime cap) |
| DEMO_PROM_RETENTION | 6h | Prometheus time retention, also limited to 256 MB of blocks |

The generator runs continuously. Every minute a background task expires older
successful demo batches, catching up in groups of 50. It removes their raw files,
records, assessments, errors and batch metadata, including old database rows whose
raw files were already pruned. Claims using expired records are invalidated until
the next aggregation. The latest replay target stays protected. Generated is a
lifetime count; stored and processed counts can fall as history expires.

At 800 staged batches by default (300 + 500), generation pauses and checks
every five seconds for free space. An accepted burst resumes automatically.
Restart stopped workers or PostgreSQL and allow cleanup to catch up. Pending,
processing, unconfirmed and failed captures are not expired. If failures fill
the volume, investigate the dead-letter queue before increasing capacity.
This is a batch limit, not a byte quota. PostgreSQL reuses freed space; disk
usage may not shrink immediately. Aggregation history is pruned to about
500 runs. Prometheus WAL and current head need extra disk beyond block retention.
Container logs rotate at 2 × 5 MB. Services have 0.5–1 CPU and 160–384 MiB limits
each. Allow roughly 3 GiB free RAM for the default demo plus space for images and
data. Running several stacks in an 8 GiB Codespace can slow startup considerably.
Worker CPU and memory come from Linux cgroup v2, not host estimates. Unsupported
hosts show unavailable values. Worker counters reset on restart. Configured workers
remain visible when stopped; transient extra replicas are remembered for up to six
hours of retained scrape history. Processing time and rates need samples.
Grafana polls every five seconds and defaults to the last five minutes.

## Validate and stop

```sh
docker compose -p atlas-demo -f compose.demo.yml exec -T generator python - < demo/test_demo.py
python3 scripts/check_monitoring.py --demo --workers 1
# Regenerate the committed board after editing its Python source:
python3 demo/dashboard.py

# Stop only the demo. Persistent volumes are kept.
docker compose -p atlas-demo -f compose.demo.yml down
```

**Destructive reset of this demo only:** `demo/control reset --confirm-atlas-demo`.
This checks the demo volume ownership labels and runs Compose down with volumes
using a fixed project name and file. It removes demo DB, staging, broker and metrics.
Normal startup and shutdown never request a reset.
