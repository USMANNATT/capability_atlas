# Decoupling: ingestion continues without PostgreSQL

**1. Start the full demo with 1 worker** from the project root. Run each block separately.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2.** Stop only PostgreSQL. Wait 30–40 seconds. In [RabbitMQ](http://localhost:35672/#/queues), open **synthetic.batches**. **Ready** grows because the generator still publishes. With one worker, **Unacked** can be at most one.
```bash
docker compose -p atlas-demo -f compose.demo.yml stop postgres
```

**3.** Restart PostgreSQL. Wait for PostgreSQL to become healthy. The worker reconnects and **Ready** falls without restarting ingestion.
```bash
docker compose -p atlas-demo -f compose.demo.yml start postgres
```

**4. Close all demo containers before the next test.** Saved data and the batch count survive shutdown.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
