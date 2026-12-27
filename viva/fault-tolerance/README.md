# Fault tolerance: crash one demo worker

**1. Start the full demo with 2 workers** from the project root. Run each block separately.
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build --scale worker=2
```

A worker acknowledges a batch only after PostgreSQL commits. If it crashes before
the ACK, RabbitMQ requeues the delivery. Another worker can finish it. If the
commit already succeeded, the batch ID prevents a second write.

In [Grafana](http://localhost:33000/d/atlas-live-demo), note **Fault tolerance → Delivered again** before the crash. Open [Demo RabbitMQ](http://localhost:35672/#/queues) → **synthetic.batches**. Watch **Redelivered**.

**2. Give them work.**
```bash
demo/control burst 100
```

**3. While both workers are busy (Unacked = 2), crash Worker 1.**
```bash
docker kill atlas-demo-worker-1
```

Look for **Delivered again** to increase in Grafana and **Ready** for the backlog draining.
Worker 2 keeps processing. Ready may not visibly increase because redelivery can
be immediate. If there is no redelivery, the worker may have already acknowledged
its batch. A normal stop can finish the batch first, so it is not the same test.

**4. Close all demo containers before the next test.** Saved data and the batch count survive shutdown.
```bash
docker compose -p atlas-demo -f compose.demo.yml down
```
