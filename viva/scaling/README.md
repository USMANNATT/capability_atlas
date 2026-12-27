# Scaling: 1 worker → 4 workers

**1. Start the full demo with 1 worker** from the project root.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2. Send a burst of 100 batches.** A burst creates batches back-to-back instead of waiting 10 seconds between them. Choose any number from 1 to 100.
```bash
demo/control burst 100
```

**3. While batches are waiting, scale to four workers.**
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --scale worker=4 worker
```

In [Demo Grafana](http://localhost:33000), compare **Active workers**, **Batches / min** and **Waiting** before and after scaling.

**4. Close all demo containers before the next test.** Saved data stays intact.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
