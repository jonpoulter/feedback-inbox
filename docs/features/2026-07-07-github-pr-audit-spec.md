# GitHub PR lifecycle audit — specification

## Purpose

Capture the full PR lifecycle in the Runlayer audit log by mapping GitHub webhooks
(delivered via Smee.io → `POST /api/v1/webhooks/github`) into typed audit events.
Graphite is optional review UX only; all events are GitHub-sourced.

## Success criteria

- [ ] Smee relays `check_run`, `pull_request`, `pull_request_review`, `workflow_run` to localhost
- [ ] Each of the five PR checks records `dev.gate.completed` with distinct `gate_category`
- [ ] Human and bot reviews record `dev.review.completed` with `actor_type`
- [ ] Merge records `dev.merge.completed`
- [ ] Post-merge automation records `dev.gate.completed` with `gate_category: automation`
- [ ] Events correlate to Cursor sessions via `cursor-session` PR-body marker or `head_branch`

## Event vocabulary

| Audit event | When |
|-------------|------|
| `dev.pr.updated` | PR opened or new commits pushed |
| `dev.gate.completed` | Check or workflow finished (CI, bots, automation) |
| `dev.review.completed` | Formal PR review submitted |
| `dev.merge.completed` | PR merged to base branch |

## Discriminators (same event type, different source)

Every GitHub-mapped payload includes:

| Field | Value | Meaning |
|-------|-------|---------|
| `source` | `github_webhook` | Ingest path (vs `cursor_hook`, `manual_cli`) |
| `github_event` | e.g. `check_run` | Raw `X-GitHub-Event` header |
| `github_action` | e.g. `completed` | Payload `action` field |
| `github_delivery_id` | UUID | `X-GitHub-Delivery` (dedup key) |

Gate events add: `gate_name`, `gate_category`, `conclusion`, `actor`, `actor_type`.

Review events add: `reviewer`, `decision`, `actor_type`, optional `gate_category` for bots.

## Explicit webhook → audit mapping

### 1. `check_run` + `action: completed`

**Emit:** `dev.gate.completed`  
**Ignore:** `created`, `requested_action`, `rerequested`; `status != completed`

| Audit field | GitHub JSON path | Notes |
|-------------|------------------|-------|
| `gate_name` | `check_run.name` | Job/check display name |
| `conclusion` | `check_run.conclusion` | `success`, `failure`, `neutral`, `skipped`, `cancelled`, `timed_out`, `action_required` |
| `actor` | `check_run.app.slug` | e.g. `github-actions`, `cursor` |
| `actor_type` | derived | `github_actions` if slug is `github-actions`; else `bot` |
| `gate_category` | classified | See classification table below |
| `pr_number` | `check_run.pull_requests[0].number` | First linked PR; may be absent on `main` push |
| `head_branch` | `check_run.pull_requests[0].head.ref` | Fallback: `check_run.check_suite.head_branch` |
| `pr_url` | `check_run.pull_requests[0].html_url` | |
| `session_id` | `pull_request.body` | Regex `<!-- cursor-session:([^>]+) -->` on linked PR body* |
| `check_run_id` | `check_run.id` | Dedup component |

\* Session id requires PR body; not available on check_run alone — filled when `pull_requests[0]` is present.

### 2. `pull_request_review` + `action: submitted`

**Emit:** `dev.review.completed`  
**Ignore:** `edited`, `dismissed`

| Audit field | GitHub JSON path | Notes |
|-------------|------------------|-------|
| `reviewer` | `review.user.login` | |
| `actor_type` | `review.user.type` | `User` → `human`; `Bot` → `bot` |
| `decision` | `review.state` | `approved`, `changes_requested`, `commented` |
| `ref` | `pull_request.head.ref` | Branch name (legacy field) |
| `pr_number` | `pull_request.number` | |
| `head_branch` | `pull_request.head.ref` | |
| `pr_url` | `pull_request.html_url` | |
| `session_id` | `pull_request.body` | `cursor-session` marker |
| `gate_category` | derived | `bugbot` when reviewer matches config; else omitted |
| `review_id` | `review.id` | Dedup component |

### 3. `pull_request`

| `action` | Condition | Emit |
|----------|-----------|------|
| `opened` | — | `dev.pr.updated` |
| `synchronize` | — | `dev.pr.updated` |
| `closed` | `pull_request.merged == true` | `dev.merge.completed` |
| `closed` | `merged == false` | *(ignored)* |
| other | — | *(ignored)* |

**`dev.pr.updated` fields:**

| Audit field | GitHub JSON path |
|-------------|------------------|
| `action` | `action` |
| `pr_number` | `pull_request.number` |
| `head_branch` | `pull_request.head.ref` |
| `pr_url` | `pull_request.html_url` |
| `session_id` | `pull_request.body` |

**`dev.merge.completed` fields:**

| Audit field | GitHub JSON path |
|-------------|------------------|
| `merged_by` | `sender.login` |
| `ref` | `pull_request.head.ref` |
| `sha` | `pull_request.merge_commit_sha` |
| `pr_number` | `pull_request.number` |
| `head_branch` | `pull_request.head.ref` |
| `pr_url` | `pull_request.html_url` |
| `session_id` | `pull_request.body` |

### 4. `workflow_run` + `action: completed`

**Emit:** `dev.gate.completed` **only** when `workflow_run.name` matches `workflow_names.automation` in config (post-merge “find critical bugs”).  
**Ignore:** all other workflow names (CI/compliance already captured via `check_run`).

| Audit field | GitHub JSON path |
|-------------|------------------|
| `gate_name` | `workflow_run.name` |
| `conclusion` | `workflow_run.conclusion` |
| `actor` | `workflow_run.actor.login` |
| `actor_type` | `workflow_run.actor.type` → `User`/`Bot` mapped to `human`/`bot` |
| `gate_category` | `automation` |
| `head_branch` | `workflow_run.head_branch` |
| `pr_number` | `workflow_run.pull_requests[0].number` | if present |
| `workflow_run_id` | `workflow_run.id` | Dedup component |

## Gate classification (`gate_category`)

Evaluated in order (first match wins); config: [`audit/github_gate_config.yaml`](../../audit/github_gate_config.yaml).

| `gate_category` | Match rule | Your stack |
|-----------------|------------|------------|
| `ci` | Exact `check_run.name` | Backend tests, Frontend tests |
| `compliance` | Exact `check_run.name` | Dependency compliance gate (advisory) |
| `security` | Regex on `check_run.name` | Cursor Security Agent check name |
| `bugbot` | Regex on `check_run.name` OR reviewer login | BugBot |
| `automation` | Regex on `workflow_run.name` | Cursor Automation “find critical bugs” |
| `other` | Fallback | Unknown checks (still recorded) |

## Dedup

Skip if `(github_delivery_id, event_name, resource_id)` seen within TTL (1 h).

`resource_id` = `check_run.id` | `review.id` | `pull_request.number`+`action` | `workflow_run.id`

## Session marker

Embed in PR description when opening from Cursor:

```html
<!-- cursor-session:<conversation_id> -->
```

## Source comparison

| Path | `source` value | Typical events |
|------|----------------|----------------|
| Cursor hooks | *(omit or `cursor_hook` via `hook_event`)* | `dev.work.*`, `dev.tool.*` |
| GitHub webhook bridge | `github_webhook` | `dev.gate.*`, `dev.review.*`, `dev.merge.*`, `dev.pr.*` |
| `scripts/audit_event.py` | `manual_cli` | `dev.review.*`, `dev.merge.*` |

## Smee configuration

GitHub repo webhook:

- URL: `https://smee.io/<channel>`
- Events: Check runs, Pull requests, Pull request reviews, Workflow runs
- Secret: `GITHUB_WEBHOOK_SECRET`

Local relay: `scripts/start-smee.sh` → `http://localhost:8787/api/v1/webhooks/github`
