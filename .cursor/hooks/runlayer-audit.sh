#!/usr/bin/env bash
# Fail-open Cursor hook: emit Runlayer audit events for agent lifecycle events.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd)" || { echo '{}'; exit 0; }
cd "$ROOT" || { echo '{}'; exit 0; }

HOOK_EVENT="${1:-}"
if [ -z "$HOOK_EVENT" ]; then
  echo '{}'
  exit 0
fi

if [ -x ".venv/bin/python" ]; then
  PYTHON=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="python3"
else
  echo '{}'
  exit 0
fi

"$PYTHON" -m audit.hook_emit "$HOOK_EVENT" || true
echo '{}'
exit 0
