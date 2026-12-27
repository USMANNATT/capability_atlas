# Fault tolerance: crash one demo worker

A worker acknowledges a batch only after PostgreSQL commits. If it crashes before
the ACK, RabbitMQ requeues the delivery. Another worker can finish it. If the
commit already succeeded, the batch ID prevents a second write.

Run from the project root with the demo running. Open [Demo RabbitMQ](http://localhost:35672/#/queues)
and select **synthetic.batches**. Note the **Redelivered** rate before the test.

**1. Start two demo workers.**
```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --scale worker=2 worker
```

**2. Give them work.**
```bash
demo/control burst 100
```

**3. While both workers are busy (Unacked = 2), crash Worker 1.**
```bash
docker kill atlas-demo-worker-1
```

Watch **Redelivered** for a spike and **Ready** for the backlog draining.
Worker 2 keeps processing. Ready may not visibly increase because redelivery can
be immediate. If there is no redelivery, the worker may have already acknowledged
its batch. A normal stop can finish the batch first, so it is not the same test.

**4. Restore Worker 1.**
```bash
docker start atlas-demo-worker-1
```

Check [Demo Grafana](http://localhost:33000/d/atlas-live-demo) for two active workers.
An intentional Docker kill can leave the container stopped; automatic requeue
does not depend on Docker restarting it.
