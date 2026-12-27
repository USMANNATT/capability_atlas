# Demonstrate recovery without touching the project queue

From the project root use the dedicated lab wrapper. It fixes the project name
to atlas-viva, replaces both data mounts with named volumes, disables the
private AI env file and uses an internal HTTP stub. Keep these ports private.
The credentials are deliberately public test values, suitable only for this lab.
Reserve the project name exclusively for this disposable stack.

```sh
scripts/demo/stack build ingest
scripts/demo/stack up -d --build --scale worker=4
```

Wait for [Grafana](http://localhost:13000) to return a login page. Sign in as
admin with password `demo-only`. Open Viva board. Allow 20 seconds for initial
samples. Use the Ports tab in Codespaces. Prometheus is on 19090 and the
demo dashboard is on 18080. Every scenario command writes a purple annotation.
All commands below start with `scripts/demo/run`.

| Arguments | What to point at | What should happen |
|---|---|---|
| burst 10 | Queues and Workers | Each synthetic delivery contains 250 stories, one invalid row and 11 test assessments. Stored rows grow. |
| compare | Viva throughput and replica count | Runs 50 batches on one worker, waits for drain and rate-window separation, then repeats on four. Allow several minutes. Compare drain time too. CPU limits can mask gains. WorkerDown is expected while scaled down. |
| scale 1 or scale 4 | At a glance | DNS discovers replicas automatically. Expected count remains four for this experiment. |
| db-down then burst 32 | Database and queue | Keep PostgreSQL down for about 150 seconds. Four deliveries stay outstanding, waiting depth exceeds 20 and both database and backlog alerts should fire. |
| kill then restart | Worker starts and redeliveries | During that outage kill worker 1 with a delivery in flight. Wait 20 seconds before restarting. RabbitMQ releases its work. A short gap can be invisible at scrape resolution. |
| db-up | Viva and alert list | Wait up to a minute for connection backoff. Database returns to one, waiting depth reaches zero and alerts clear. |
| replay | At a glance and Prometheus | Once drained, record the count, replay the last good ID and verify the count stays fixed while `sum(duplicate_deliveries_total)` rises. |
| poison | Workers and Queues | A deliberately damaged synthetic payload fails verification three times, with two retries and one dead letter. Growth clears after two minutes even though the message remains. |
| ai-down then ai-up | AI enrichment | Wait for the red breaker and 503 spike before recovery. The stub fails both routes until restored. New batches trigger rebuilds. No Gemini traffic leaves the lab. |

The demo mimics job reporting for synthetic files. No public data is collected.
Run the checks while both comparison windows are within the last 15 minutes.

```sh
python3 scripts/check_monitoring.py --url http://localhost:19090
scripts/demo/stack logs state
scripts/demo/stack exec -T postgres psql -U atlas -c 'select count(*) from records'
```

For a pause, use `scripts/demo/stack stop`. To discard only this lab and its
synthetic volumes, use `scripts/demo/stack down -v`. Never substitute the
regular project Compose command for lab cleanup.
