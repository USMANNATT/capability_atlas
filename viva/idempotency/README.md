# Idempotency: process the same batch twice

**1. Start the full demo with 1 worker** from the project root. Run each block separately.
```bash
DEMO_INTERVAL=3600 docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2.** The generator runs once, then waits an hour. After the first batch finishes and the queue drains, count only the latest batch and replay it. Retention can change the overall row count.
```bash
docker compose -p atlas-demo -f compose.demo.yml exec -T postgres psql -U synthetic -d atlas_demo -c "SELECT batch_id,count(*) FROM records WHERE batch_id=(SELECT batch_id FROM batches WHERE status='done' ORDER BY collected_at DESC LIMIT 1) GROUP BY batch_id;"
demo/control duplicate
```

**3.** Wait for the replay to finish. Look for **duplicate**, **records_stored: 0**, and the same row count as before.
```bash
docker compose -p atlas-demo -f compose.demo.yml logs --since 2m worker | grep duplicate
docker compose -p atlas-demo -f compose.demo.yml exec -T postgres psql -U synthetic -d atlas_demo -c "SELECT batch_id,count(*) FROM records WHERE batch_id=(SELECT batch_id FROM batches WHERE status='done' ORDER BY collected_at DESC LIMIT 1) GROUP BY batch_id;"
```

**4. Close all demo containers before the next test.** Saved data and the batch count survive shutdown.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
