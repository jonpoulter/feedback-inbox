#!/usr/bin/env bash
# Relay GitHub webhooks to the local Runlayer replica via a Smee.io channel.
#
# Prereqs:
#   * The replica is running:  .venv/bin/uvicorn runlayer_replica.server:app --port 8787
#   * A Smee channel exists (create one at https://smee.io/new)
#   * SMEE_CHANNEL_URL is set (in .env or the environment)
#
# The GitHub repo webhook should POST to the same SMEE_CHANNEL_URL with events:
#   Check runs, Pull requests, Pull request reviews, Workflow runs
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load SMEE_CHANNEL_URL from .env if not already exported.
if [[ -z "${SMEE_CHANNEL_URL:-}" && -f "${ROOT}/.env" ]]; then
  # shellcheck disable=SC1091
  SMEE_CHANNEL_URL="$(grep -E '^SMEE_CHANNEL_URL=' "${ROOT}/.env" | tail -n1 | cut -d= -f2-)"
fi

TARGET_PORT="${RUNLAYER_REPLICA_PORT:-8787}"
TARGET_URL="http://localhost:${TARGET_PORT}/api/v1/webhooks/github"

if [[ -z "${SMEE_CHANNEL_URL:-}" ]]; then
  cat >&2 <<EOF
Error: SMEE_CHANNEL_URL is not set.

  1. Create a channel at https://smee.io/new
  2. Add it to .env:      SMEE_CHANNEL_URL=https://smee.io/<your-channel>
  3. Re-run this script.
EOF
  exit 1
fi

echo "Relaying ${SMEE_CHANNEL_URL} -> ${TARGET_URL}"
exec npx --yes smee-client --url "${SMEE_CHANNEL_URL}" --target "${TARGET_URL}"
