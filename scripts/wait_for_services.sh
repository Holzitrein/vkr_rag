#!/bin/sh
# Block until all alert-fin healthz endpoints return 200, or fail with
# a clear message after $TIMEOUT seconds (default 180). Used as a precondition
# by `make e2e` and by the e2e pytest fixtures.

set -e

TIMEOUT="${TIMEOUT:-180}"
INTERVAL="${INTERVAL:-3}"

# Service URL list — all hit /healthz and expect HTTP 200.
SERVICES="
ingest|http://localhost:8010/healthz
context-collector|http://localhost:8020/healthz
llm|http://localhost:8030/healthz
telegram-bot|http://localhost:8040/healthz
prometheus|http://localhost:9090/-/ready
grafana|http://localhost:3000/api/health
loki|http://localhost:3100/ready
chaos-controller|http://localhost:8090/healthz
"

check_one() {
    name="$1"
    url="$2"
    code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 3 "$url" || echo "000")
    if [ "$code" = "200" ]; then
        echo "  OK   $name ($url) -> $code"
        return 0
    fi
    echo "  WAIT $name ($url) -> $code"
    return 1
}

deadline=$(( $(date +%s) + TIMEOUT ))
attempt=0

while :; do
    attempt=$((attempt + 1))
    all_ok=1
    echo "--- attempt $attempt ---"
    echo "$SERVICES" | while IFS='|' read -r name url; do
        [ -n "$name" ] || continue
        check_one "$name" "$url" || exit 1
    done
    rc=$?
    if [ $rc -eq 0 ]; then
        echo "All services healthy."
        exit 0
    fi
    now=$(date +%s)
    if [ "$now" -ge "$deadline" ]; then
        echo "Timeout after ${TIMEOUT}s — some services never became ready."
        exit 1
    fi
    sleep "$INTERVAL"
done
