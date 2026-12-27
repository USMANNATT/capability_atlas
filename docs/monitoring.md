# Pipeline health

Start with [At a glance](http://localhost:3000). Compare online and expected workers,
then waiting work and failed attempts. Inspect freshness before trusting the
claims dashboard. The top timestamp is time since the last successful run.
A missing report means the job has not reported to this gateway.

| Board | How to read it |
|---|---|
| At a glance | Compare rates over a full minute. Published includes replays and dead-letter publications. Ready depth is the direct backlog measurement. Open Grafana Alerting for individual firing rules. |
| Workers | Ready means idle and online; Busy means handling a delivery. Offline means no current reading for a configured replica. The state exporter lists every worker from 1 through EXPECTED_WORKERS using `worker_expected`. The status strip always shows all replicas; the worker filter applies only to the live bars. Both bars count work since each replica started. |
| Queues | Ready messages wait for workers. Unacknowledged ones have been delivered. Positive one-minute change means backlog growth; negative means draining. Compare unacknowledged batches with connected consumers (prefetch one). Workers not connected measures the shortfall against the configured target, including planned stops. |
| Ingestion and sources | Compare the most recently reported source results with time since each success. A job can fail after a successful fetch. |
| Data and database | Distinguish exporter health from PostgreSQL availability. Check connections, database size, batch status and stored records. |
| AI enrichment | Requests today and budget usage come from PostgreSQL and the configured cap. Cache hits and 503 errors count events since scheduler startup. A zero count is not a provider health check. |
| Viva board | Match purple annotation times to replica counts, throughput and recovery. See [the lab guide](viva-guide.md). |

## At a glance

Grafana opens **At a glance** with a five-minute window and five-second
refresh. Use the links at the top for more detail. The big value is the latest
sample. The area below it shows recent history. Only the failure count looks
back 15 minutes at each sample.

| Tile | PromQL | Existing metrics |
|---|---|---|
| Pipeline is up | `((max(up{job="rabbitmq"}) > bool 0) * (max(pg_up) > bool 0) * (sum(up{job="workers"}) > bool 0) * (max(up{job="api"}) > bool 0)) or vector(0)` | up (RabbitMQ, workers, API), pg_up |
| Workers online | `(sum(up{job="workers"})) or vector(0)` <br> `max(expected_workers) or vector(0)` | up, expected_workers (sets the green threshold) |
| Batches waiting | `(max(pipeline:ready)) or vector(0)` | pipeline:ready |
| Failed batches (last 15 min) | `(round(sum(increase(batches_dead_lettered_total[15m])))) or vector(0)` | batches_dead_lettered_total |
| Records stored | `(sum(pipeline_records)) or vector(0)` | pipeline_records |
| Claims on the dashboard | `(clamp_min(max(claims_written) - max(claims_insufficient_evidence), 0)) or vector(0)` | claims_written, claims_insufficient_evidence |
| Last ingestion | `(clamp_min((time() - max(source_success_timestamp_seconds > 0 or ingestion_last_success_timestamp_seconds > 0)) / 60, 0.001)) or vector(0)` | source_success_timestamp_seconds, ingestion_last_success_timestamp_seconds |
| Last aggregation | `(clamp_min((time() - max(aggregation_last_success_timestamp_seconds > 0)) / 60, 0.001)) or vector(0)` | aggregation_last_success_timestamp_seconds |
| Scheduled sources | `((max(source_health) > 1) or (min(source_health >= 0) == 0) or max(source_health >= 0)) + 1 or vector(0)` | source_health: failures and delays take priority over waiting and fresh. Disabled sources are ignored. |
| Active alerts | `sum(grafana_alerting_alerts{state="alerting"}) or vector(0)` | grafana_alerting_alerts |
| Dead letters | `max(pipeline:dead) or vector(0)` | pipeline:dead |
| Failed attempts · 15 min | `round(sum(increase(batches_failed_total[15m]))) or vector(0)` | batches_failed_total |

**Reading zeros.** A missing scrape must never suggest success. The pipeline
requires each core check to answer. Worker count uses the expected replica
count as the graph maximum, so three of four workers is yellow. Missing
counts fall back to zero. Gray zero can indicate either no activity or
unavailable data. The run tiles reserve zero for a missing success timestamp
and show **No run yet** in gray. A fresh success uses a tiny positive floor
that rounds to **0 min ago**. Yellow starts just after two hours, red at four.

**Counting failures.** There is no exact time series for distinct failed
batch IDs. The estimate uses terminal dead-letter events, excluding ordinary
retries. Invalid messages and repeated quarantine can also contribute.
The claims count uses the most recent aggregation report. A failed job can
report zero even if the previous dashboard snapshot is still visible.

The dashed line is the 20-message waiting limit. The second chart compares
broker publications per minute with successful processing. A widening gap
suggests growing backlog. Replays and dead-letter publications affect the
broker counter, so read actual depth from the first chart.

## Configuration

Compose binds published ports to loopback. Keep port forwards private. Set
GF_SECURITY_ADMIN_PASSWORD before first boot. The Grafana database retains
that initial credential across restarts. GF_AUTH_ANONYMOUS_ENABLED defaults to
false and only grants Viewer when enabled. Use EXPECTED_WORKERS for both the
normal Compose count and alert baseline. A CLI scale override changes only the
actual count. SCRAPE_SECONDS accepts integers 5–15. Rates use one minute or
longer. Prometheus keeps up to 7 days or 1 GB and is limited to 512 MiB RAM.
Job metrics are persisted every 30 seconds. One-shot pushes are best effort.
Failed pushes log an event. An unconfirmed pending publication may complete
without new fetches. Grouped source series retain the previous last success.
Retire obsolete source groups explicitly when removing a source.

Workers resolve Compose service replica names against their local IP at
startup (project-worker-1 through 32), then try reverse lookup. Unknown
identity is visible and fails validation. Prometheus discovers all replicas
with Docker DNS. No Docker socket is needed in the default stack.
Optional `docker compose --profile resources up -d cadvisor` mounts sensitive
host paths including Docker's socket read-only. Use only on a trusted native
Linux host. Desktop and WSL can omit container labels. Resource metrics are available in Prometheus rather than the compact Workers view. Database state uses the existing
connection settings with a read-only session. The PostgreSQL exporter uses
the existing database account. Restrict access to this private network.

## Metric dictionary

C means counter, G gauge and H histogram. Counter values reset on process
restart. For histograms Prometheus also exposes bucket (le), sum and count.
All worker series include worker. Infrastructure labels job and instance are
implicit. The last column identifies the board or diagnostic use.

| Metric | Type | Additional labels | Meaning | Board |
|---|---|---|---|---|
| batches_processed_total | C | — | Committed new batches acknowledged | At a glance, Viva |
| batches_failed_total | C | — | Unsuccessful attempts including retries | At a glance |
| batches_retried_total | C | — | Negative acknowledgements with requeue | Workers |
| batches_dead_lettered_total | C | — | Confirmed dead-letter publications settled | Workers, diagnostics |
| rows_written_total | C | — | Committed records inserted or updated | Workers |
| records_skipped_total | C | reason | Invalid, duplicate in batch or older input | Workers |
| checksum_failures_total | C | — | Size or digest mismatch attempts | Workers |
| duplicate_deliveries_total | C | — | Already committed batch delivered again | Viva |
| db_errors_total | C | — | Database exceptions | Workers |
| worker_busy | G | — | One while handling a message | Workers |
| worker_started_timestamp_seconds | G | — | Process start time | Workers |
| worker_last_success_timestamp_seconds | G | — | Last successful new delivery, zero before first | Workers, diagnostics |
| worker_info | G | version | Replica identity | Worker selector |
| batch_processing_seconds | H | — | Delivery through settlement, including backoff | Workers, At a glance |
| ai_calls_total | C | model,status | Primary or fallback attempts and cached answers | AI |
| ai_call_latency_seconds | H | — | Provider attempt duration | Prometheus only |
| ai_503_total | C | — | Provider unavailable responses | AI |
| ai_cache_hits_total | C | — | Cached answers reused | AI |
| ai_rejected_total | C | reason | Verification rejected a returned answer | AI |
| ai_daily_calls_used, ai_daily_cap | G | — | Committed request budget used and configured limit | AI |
| ai_circuit_breaker_open | G | — | Breaker state for latest helper instance | Grafana alert |
| ai_active_model | G | model | Last selected route | AI |
| active_websocket_connections | G | — | Active WebSocket handlers | Data and database |
| websocket_messages_pushed_total | C | — | Refresh messages sent | Data and database |
| http_requests_total | C | route,status | Bounded route and status class | Data and database |
| http_request_duration_seconds | H | route | HTTP handler duration | Data and database |
| ingestion_last_run_timestamp_seconds, aggregation_last_run_timestamp_seconds | G | — | Most recent completed attempt | Job diagnostics |
| ingestion_last_success_timestamp_seconds, aggregation_last_success_timestamp_seconds | G | — | Last successful job completion | At a glance |
| ingestion_last_run_success, aggregation_last_run_success | G | — | Latest result, one for success | Ingestion |
| ingestion_duration_seconds, aggregation_duration_seconds | G | — | Latest job time | Ingestion |
| fetch_success, fetch_duration_seconds, bytes_fetched | G | source | All requests succeeded, elapsed seconds and bytes in last source group | Ingestion |
| fetch_last_success_timestamp_seconds | G | source | Latest successful source group | Ingestion |
| batches_published, source_batches_published | G | — or source | Confirmed publication count per job or participating group. Never sum groups. | Ingestion |
| claims_written, claims_insufficient_evidence | G | — | Retained claims and withheld subset | Data |
| atlas_claims_last_run_seconds, atlas_claims_duration_seconds, atlas_claims_written, atlas_claims_failed | G | — | Legacy job compatibility values | Diagnostics |
| pipeline_state_up | G | — | All read-only queries succeeded | Checker |
| pipeline_batches, oldest_pending_batch_age_seconds | G | status or — | Batch totals and age since oldest pending retry update | Data, Ingestion |
| pipeline_records | G | source,tier | Stored record count | Data, Viva |
| pipeline_claims | G | domain | Retained claim count | Data |
| pipeline_processing_errors | G | stage | Stored processing errors | Data |
| expected_workers | G | — | Configured baseline | At a glance, Viva |
| up, pg_up | G | job | Scrape and database availability | At a glance, Data |
| pg_stat_activity_count, pg_database_size_bytes | G | datname and exporter dimensions | Connections and database size | Data |
| pg_stat_database_xact_commit | C | datname | Committed transactions | Data |
| rabbitmq_queue_messages, rabbitmq_queue_messages_ready, rabbitmq_queue_messages_unacked, rabbitmq_queue_consumers | G | queue,vhost | Main and dead queue occupancy and consumers | Queues, At a glance |
| rabbitmq_global_messages_received_total, rabbitmq_global_messages_delivered_total, rabbitmq_global_messages_acknowledged_total, rabbitmq_global_messages_redelivered_total | C | protocol and broker dimensions | Broker traffic | Queues, Viva |
| grafana_alerting_alerts | G | state | Grafana alert instances | At a glance, Viva |
| container_cpu_usage_seconds_total, container_memory_working_set_bytes | C, G | Compose service and replica | Optional CPU time and memory | Workers |
| pipeline:workers, pipeline:ready, pipeline:dead | recorded | — | Reachable workers, ready depth and quarantined depth | At a glance, Viva |
| pipeline:batches_per_minute, worker:batches_per_minute | recorded | — or worker | Successful throughput | At a glance, Viva |
| pipeline:error_ratio, queue:backlog_growth | recorded | — | Failed attempt fraction and ready depth slope | At a glance, Queues |
| worker:batch_p50_seconds, worker:batch_p95_seconds | recorded | worker | Median and 95th percentile durations | Diagnostics, At a glance |

## Alerts and changes

Grafana evaluates every ten seconds. See the alerts list in
[generate.py](../monitoring/generate.py) for thresholds, hold times and
recovery notes. The internal webhook logs firing and resolved names to
`docker compose logs state`. Staleness uses the last success or gateway
startup when no success exists. No data from a stopped monitoring service
can suppress an alert. Run the target checker separately. In this project
pending means a database retry, not an untouched message in RabbitMQ.

To add a metric, register it in the owning process registry, initialize
bounded labels, update it at the existing success or failure boundary,
and test exposition. Add a panel in the generator and document the unit.
Run `python3 monitoring/generate.py`, commit the generated files and restart
Grafana for alert changes. Restart Prometheus after editing rules. Validate
with `docker compose exec prometheus promtool check config /tmp/prometheus.yml`,
`docker compose exec prometheus promtool check rules /tmp/recording.yml`,
`sh scripts/test_postgres.sh` and the checker. The checker uses all selector
values and each dashboard’s default time range for historical queries. Grafana's native alert
list has no PromQL target.

Reference configuration: [Prometheus discovery](https://prometheus.io/docs/prometheus/latest/configuration/configuration/),
[Grafana file provisioning](https://grafana.com/docs/grafana/latest/alerting/set-up/provision-alerting-resources/file-provisioning/),
[RabbitMQ metrics](https://www.rabbitmq.com/docs/prometheus),
[Pushgateway](https://github.com/prometheus/pushgateway),
[Postgres exporter](https://github.com/prometheus-community/postgres_exporter)
and [cAdvisor](https://github.com/google/cadvisor).

## Automatic source checks

In **Ingestion and sources**, select a feed or keep All. The state exporter
reads atomic reports from shared staging and committed worker counts from
PostgreSQL. The application refreshes the same health view every 30 seconds.

| Signal | Prometheus metrics | Meaning |
|---|---|---|
| Status | `source_health` | Gray: off (−1) or never run (0); green: healthy (1); yellow: overdue by over 60s or in backoff (2); red: failed (3). |
| Timing | `source_success_timestamp_seconds`, `source_due_timestamp_seconds`, `source_checked_timestamp_seconds`, `source_changed_timestamp_seconds` | Last success, next check, latest attempt and last changed publication. Zero means unknown. |
| Checks | `source_runs_ok`, `source_runs_failed`, `source_unchanged`, `source_duration_seconds`, `source_interval_seconds` | Persisted totals and latest duration/interval; unchanged includes empty inbox scans. |
| Records | `source_records_fetched`, `source_records_inserted`, `source_records_updated`, `source_records_skipped` | Cumulative rows read and writes/skips for completed single-source batches since migration 003. Unchanged captures do not reach the parser. Invalid rows are processing errors, not duplicate skips. |
| Downstream | `pipeline:ready`, `pipeline:workers`, `aggregation_last_success_timestamp_seconds` | Waiting messages, workers online and last successful claims refresh. |

A recent global success can hide a failing provider. Check the individual
status and next scheduled time before replaying anything. Legacy mixed batches
are reflected in database totals but not attributed to individual scheduled runs.
