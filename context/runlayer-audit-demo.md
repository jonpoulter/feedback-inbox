# Runlayer audit demo — local replica

## Quick start

```bash
# Terminal 1 — local Runlayer cloud replica + viewer
.venv/bin/uvicorn runlayer_replica.server:app --port 8787

# Terminal 2 — optional: set env (defaults work for local demo)
export RUNLAYER_BASE_URL=http://localhost:8787
export RUNLAYER_API_KEY=rl_local_demo
export RUNLAYER_ALLOW_INSECURE_TRANSPORT=1

# Emit a test event via the real SDK
.venv/bin/python -c "
from runlayer_sdk import send_runlayer_preflight
from audit.runlayer_client import get_runlayer_client
send_runlayer_preflight(get_runlayer_client())
"

# Record human review + merge (demo)
.venv/bin/python scripts/audit_event.py record-review --ref feature/foo --decision approved
.venv/bin/python scripts/audit_event.py record-merge

# Open viewer
open http://localhost:8787
```

## Cursor hooks

Configured in `.cursor/hooks.json` — lifecycle events publish to the replica via `runlayer-hooks-sdk`.

## Optional git post-merge hook

```bash
cat > .git/hooks/post-merge <<'EOF'
#!/usr/bin/env bash
cd "$(git rev-parse --show-toplevel)" && .venv/bin/python scripts/audit_event.py record-merge
EOF
chmod +x .git/hooks/post-merge
```

## Reset to a clean slate

Delete (or empty) the log file to start a fresh chain:

```bash
rm -f audit-log.jsonl
```

The replica self-heals: on the next event `AuditLog` notices the file is missing/empty
and restarts the chain from genesis (`seq` 1, `prev_hash` all-zero), so verification stays
green. No server restart is required — but note the running `uvicorn` process must already
be running this fixed code (restart it if it predates the fix).

## Captured identity fields

Every hook event records who instructed the work and which agent ran it, mapped in
`audit/events.py` from the Cursor hook stdin payload:

| Log field | Cursor payload field | Meaning |
|-----------|----------------------|---------|
| `user_email` | `user_email` | Human who instructed the work (can be `null`) |
| `agent_model` | `model` | Agent/model doing the work |
| `agent_model_id` | `model_id` | Fully-qualified model id |
| `cursor_version` | `cursor_version` | Cursor client version |
| `session_id` | `conversation_id` / `session_id` | Chat session |
| `generation_id` | `generation_id` | Generation within the session |

### Subagent folding

`subagentStart` is hooked and mapped to `dev.subagent.started`. The viewer folds child
subagent sessions (matched by `subagent_session_id` → `parent_session_id`) into the parent
session timeline. For logs captured before this hook existed, a temporal fallback folds
child-only sessions that occur between a parent's intended work and agent-completed events.

Cursor hooks have **no dedicated agent-id** field, so `agent_model` (the model name) is the
closest stable identifier of the agent. The viewer surfaces `user_email` and `agent_model` in
each session header plus a "Users" KPI.

**Caveat:** `beforeSubmitPrompt`, `afterAgentResponse`, `beforeMCPExecution`, and `stop` do not fire for cloud
agents, and `user_email` may be `null`, so identity fields can be empty for some events.

## Switching to real Runlayer

Set `RUNLAYER_BASE_URL` and `RUNLAYER_API_KEY` to your tenant; remove `RUNLAYER_ALLOW_INSECURE_TRANSPORT`. Enable session-monitoring client in Runlayer settings.
