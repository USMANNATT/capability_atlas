#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
image=$(docker build -q -f Dockerfile.worker --target tests .)
broker=$(docker run -d --network none --hostname isolated --pull never rabbitmq:4-alpine)
db=""
cleanup() {
    if [ -n "$db" ]; then docker rm -fv "$db" >/dev/null; fi
    docker rm -fv "$broker" >/dev/null
}
trap cleanup EXIT
# Trust is restricted to this temporary network namespace. No host ports or mounts.
db=$(docker run -d --network "container:$broker" --pull never -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine)
for attempt in $(seq 1 45); do
    if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 &&
       docker exec -u rabbitmq "$broker" sh -c 'test -s /var/lib/rabbitmq/.erlang.cookie && rabbitmq-diagnostics -q check_port_listener 5672' >/dev/null 2>&1; then
        docker run --rm --network "container:$broker" -e PGHOST=127.0.0.1 -e PGUSER=postgres -e PGDATABASE=postgres -e ATLAS_ISOLATED_TEST=1 -e PYTHONPATH=/app "$image" "$@"
        exit 0
    fi
    sleep 1
done
exit 1
