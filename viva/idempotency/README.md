# Idempotency: process the same batch twice

**1. Start the full demo with 1 worker** from the project root.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2.** Wait for **Waiting** and **Processing** to reach zero, then replay the last batch.
```bash
demo/control duplicate
```

**3.** Look for **duplicate** and **records_stored: 0**. New scheduled batches can still add rows.
```bash
docker compose -p atlas-demo -f compose.demo.yml logs --since 2m worker | grep duplicate
```

**4. Close all demo containers before the next test.** Saved data stays intact.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
