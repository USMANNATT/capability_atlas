# Observability: watch the backlog grow and drain

**1. Start the full demo with 1 worker** from the project root.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2.** Open [Demo Grafana](http://localhost:33000/d/atlas-live-demo). Stop the worker and watch **Active workers** fall to zero.
```bash
docker compose -p atlas-demo -f compose.demo.yml stop worker
```

**3.** Queue 50 batches. Watch **Waiting** rise, then turn red at 30. This is a dashboard threshold, not an alert notification.
```bash
demo/control burst 50
```

**4.** Restart the worker. Watch **Processed** rise and **Waiting** fall.
```bash
docker compose -p atlas-demo -f compose.demo.yml start worker
```

**5. Close all demo containers before the next test.** Saved data stays intact.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
