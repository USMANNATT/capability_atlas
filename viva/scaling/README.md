# Scaling: 1 worker → 4 workers

**1. Start the full demo with 1 worker** from the project root. Run each block separately.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2. Send a burst of 100 batches.** A burst creates batches back-to-back instead of waiting 10 seconds between them. Choose any number from 1 to 100.
```bash
demo/control burst 100
```

**3. While batches are waiting, scale to four workers.**
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --no-deps --scale worker=4 worker
```

In [Demo Grafana](http://localhost:33000), compare **Active workers**, **Batches / min** and **Waiting** before and after scaling. Watch one worker for 15 seconds first. The rate uses a rolling minute; check that four workers are online while the queue still has work.

**4. Close all demo containers before the next test.** Saved data and the batch count survive shutdown.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
