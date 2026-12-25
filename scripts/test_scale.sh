#!/bin/sh
# No host mounts, project environment, port publishing or external network.
set -eu
cd "$(dirname "$0")/.."
image=$(docker build -q --pull=false -f Dockerfile.ingest --target worker-tests .)
broker=$(docker run -d --network none --pull never --hostname isolated rabbitmq:4-alpine)
trap 'docker rm -fv "$broker" >/dev/null' EXIT
for attempt in $(seq 1 30); do
    if docker exec -u rabbitmq "$broker" sh -c 'test -s /var/lib/rabbitmq/.erlang.cookie && rabbitmq-diagnostics -q check_port_listener 5672' >/dev/null 2>&1; then
        docker run --rm --network "container:$broker" -e ATLAS_ISOLATED_TEST=1 -e PYTHONPATH=/app "$image" python tests/scale_demo.py
        exit 0
    fi
    sleep 1
done
echo "Disposable broker did not become ready" >&2
exit 1
