# Decoupling: ingestion continues without PostgreSQL

**1. Start the full demo with 1 worker** from the project root.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=1
```

**2.** Stop only PostgreSQL. Wait 30 seconds. In [RabbitMQ](http://localhost:35672/#/queues), watch **Unacked** and **Ready** increase.
```bash
docker compose -p atlas-demo -f compose.demo.yml stop postgres
```

**3.** Restart PostgreSQL. Watch the backlog drain.
```bash
docker compose -p atlas-demo -f compose.demo.yml start postgres
```

**4. Close all demo containers before the next test.** Saved data stays intact.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
