# City Pulse — Proposal Draft

## Participation
Solo project with instructor approval.

## Objective
Build a pipeline that collects city data, preserves raw inputs,
processes them reliably, and displays stored results on a live dashboard.

## Initial scope
Begin with Lahore, Pakistan.

Collect weather and air-quality data for this city.
Keep the city configurable so additional cities can be added later.

Final data sources are still to be selected.

## Planned inputs
- One weather API.
- One air-quality API.
- One CSV/file source.

## Planned pipeline
Scheduled collection → raw staging → RabbitMQ →
identical workers → PostgreSQL → WebSocket dashboard.

## Monitoring
Use Prometheus and Grafana to show pipeline health and failures.

## Planned demonstrations
- Compare 50 batches using one worker and four workers.
- Recover from a worker crash.
- Replay saved input without creating duplicate records.
- Recover from a temporary database outage.
- Show failed-message handling and monitoring alerts.

## Status
Planning only. No pipeline components have been implemented or tested.
## Responsibilities and work order

I will complete the project individually, with instructor approval.

1. Select data sources and inspect sample responses.
2. Build scheduled collection and preserve untouched raw inputs.
3. Connect RabbitMQ, workers, and PostgreSQL.
4. Implement validation, duplicate prevention, and failure recovery.
5. Build the dashboard with WebSocket updates.
6. Configure Prometheus and Grafana monitoring.
7. Run scaling and failure demonstrations.
8. Document startup instructions and results.
