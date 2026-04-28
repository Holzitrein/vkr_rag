#!/bin/sh
# Custom n8n entrypoint: import & activate workflows from /workflows on every startup.
#
# Why this approach:
#   * `n8n import:workflow --input=<file>` requires the n8n process NOT running.
#   * The n8n_data volume persists across restarts, so re-importing on every boot
#     is idempotent (n8n keys workflows by `id`, so re-import overwrites in place).
#   * `n8n update:workflow --all --active=true` activates everything we just
#     imported (n8n imports as inactive by default).
#
# Failures here are non-fatal — we always exec into `n8n start` so the UI is
# reachable even if the autoimport hits a snag (you can then import via UI).

set -e

WORKFLOWS_DIR="${WORKFLOWS_DIR:-/workflows}"

if [ -d "$WORKFLOWS_DIR" ]; then
    found=0
    for wf in "$WORKFLOWS_DIR"/*.json; do
        [ -f "$wf" ] || continue
        found=$((found + 1))
        echo "[entrypoint] importing workflow: $wf"
        if ! n8n import:workflow --input="$wf"; then
            echo "[entrypoint] WARN: failed to import $wf (continuing)"
        fi
    done

    if [ "$found" -gt 0 ]; then
        echo "[entrypoint] activating all imported workflows..."
        if ! n8n update:workflow --all --active=true; then
            echo "[entrypoint] WARN: bulk activation failed (workflows may need manual activation in UI)"
        fi
    else
        echo "[entrypoint] no workflows found in $WORKFLOWS_DIR (skipping import)"
    fi
else
    echo "[entrypoint] $WORKFLOWS_DIR not mounted (skipping autoimport)"
fi

echo "[entrypoint] starting n8n..."
exec n8n start
