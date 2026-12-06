# City Pulse

A university project for Programming for AI.

## Objective
Collect city data from multiple sources, process it reliably,
store the results, and display them on a live dashboard.

## Main learning goals
- Scalability: distribute work across multiple workers.
- Observability: monitor the pipeline and make failures visible.
- Fault tolerance: recover from failures without losing or duplicating records.

## Participation
Solo project with instructor approval.

## Current status
Step 1 feasibility is complete: a small public GitHub/Hacker News collector
preserves raw responses, creates reported candidate evidence records, and
generates a local preview. The Docker/queue/database/dashboard pipeline is
still planned and has not started.

See [docs/step1_report.md](docs/step1_report.md) for the exact commands and
limitations, and [docs/data-contract.md](docs/data-contract.md) for the
validated record format. Step 2 is complete; repository/container preparation
is next. The earlier weather exercises are preserved.
