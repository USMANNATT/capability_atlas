# Scaling: one worker versus four

Use the **demo only**. Run commands from the project root, one block at a time.
Compare the same number of batches and note the number of records too: batch sizes vary.

## 1. Start the demo

```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --build
```

Open [Grafana](http://localhost:33000/d/atlas-live-demo) and
[RabbitMQ](http://localhost:35672/#/queues). In Codespaces open forwarded ports
33000 and 35672. Select the demo queue `synthetic.batches`, not its dead-letter queue.
Wait until **Waiting** and **Processing** are both zero.

## 2. Queue 50 batches

```bash
docker compose -p atlas-demo -f compose.demo.yml stop worker
demo/control burst 50
```

Wait for **Generated** to rise by 50. The generator also makes a regular batch
every 10 seconds. Stop it after the burst to keep the queue from growing during
the timed run. Note the actual Ready count before starting.

```bash
docker compose -p atlas-demo -f compose.demo.yml stop generator
```

The generator and pipeline will show DOWN while the generator is deliberately stopped.

## 3. Process with one worker

Start a timer when you run:

```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --no-deps --scale worker=1 worker
```

Stop timing when both **Ready** and **Unacked** in RabbitMQ reach zero.
Record elapsed seconds and the change in **Stored records**.

## 4. Repeat with four workers

```bash
docker compose -p atlas-demo -f compose.demo.yml stop worker
docker compose -p atlas-demo -f compose.demo.yml start generator
demo/control burst 50
```

Wait for the burst to finish, stop generation and note the actual Ready count.
Restarting the generator can add an extra normal batch.

```bash
docker compose -p atlas-demo -f compose.demo.yml stop generator
```

Start a new timer and run:

```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --no-deps --scale worker=4 worker
docker compose -p atlas-demo -f compose.demo.yml ps worker
```

Wait for Ready and Unacked to reach zero. Compare **Active workers**, **Processing**
and **Batches / min**. The Grafana rate uses a rolling minute; for short tests
calculate each run separately:

**Batches per minute = initial Ready count × 60 ÷ elapsed seconds.**

Four workers can handle four deliveries concurrently. Startup time, record counts
and database load affect throughput, so a fourfold speedup is not guaranteed.

## 5. Restore normal demo operation

```bash
docker compose -p atlas-demo -f compose.demo.yml up -d --no-deps --scale worker=2 worker
docker compose -p atlas-demo -f compose.demo.yml start generator
```
