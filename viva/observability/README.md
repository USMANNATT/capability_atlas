# Observability: watch the backlog grow and drain

**1. Start the full demo with 1 worker** from the project root. Run each block separately.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2.** Open [Demo Grafana](http://localhost:33000/d/atlas-live-demo) and [Prometheus](http://localhost:39090/query). In Prometheus, run `sum(up{job="workers"}) or vector(0)` and compare with **Active workers** in Grafana. Stop the worker and watch **Active workers** fall to zero.
```bash
docker compose -p atlas-demo -f compose.demo.yml stop worker
```

**3.** Queue 50 batches. Watch **Waiting** rise, then turn red at 30. This is a dashboard threshold, not an alert notification.
```bash
demo/control burst 50
```

**4.** Restart the worker. Watch **Processed** rise and **Waiting** fall. Run the Prometheus query again after a few seconds to confirm one worker is back.
```bash
docker compose -p atlas-demo -f compose.demo.yml start worker
```

**5. Close all demo containers before the next test.** Saved data and the batch count survive shutdown.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
