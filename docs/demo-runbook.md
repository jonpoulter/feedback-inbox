# Agentic SDLC Demo — Live Runbook

For brand-new Cursor users, start with [cursor-101-demo-runbook.md](cursor-101-demo-runbook.md), then continue here.

Repeatable steps for each demo run. One-time setup (MCP, Slack, Linear, Sentry, Cloud Agents, Runlayer/Smee) is assumed complete.

Bug-specific repro and Linear ticket templates live here; generic Sentry guidance for Cloud Agents is in [AGENTS.md](../AGENTS.md#cursor-cloud-specific-instructions). Deeper Runlayer operator notes: [context/runlayer-audit-demo.md](../context/runlayer-audit-demo.md).

**Repo:** `jonpoulter/feedback-inbox`  
**Bug:** `GET /api/stats` divides by zero when the filtered inbox has zero items (e.g. **Reviewed** filter with no reviewed items).

### One-time setup (Runlayer + Smee)

Do this once per machine / repo (same class of work as Slack/Linear/Sentry):

1. Install the audit extra: `pip install -e ".[audit]"` (venv active).
2. Copy Runlayer + Smee vars from [`.env.example`](../.env.example) into `.env`:
   - `RUNLAYER_BASE_URL=http://localhost:8787`
   - `RUNLAYER_API_KEY=rl_local_demo` (any non-empty local key)
   - `RUNLAYER_ALLOW_INSECURE_TRANSPORT=1`
   - `SMEE_CHANNEL_URL=https://smee.io/<your-channel>` — create a channel at https://smee.io/new
3. In the GitHub repo, add a webhook that **POSTs to the same Smee URL**. Subscribe to: Check runs, Pull requests, Pull request reviews, Workflow runs.
4. Optional: set `GITHUB_WEBHOOK_SECRET` in `.env` and the same value on the GitHub webhook (HMAC). Leave empty for local demo to accept unsigned deliveries.

Without `RUNLAYER_*`, Cursor hook events are silently dropped. Without Smee running + a matching webhook, PR/CI events never reach the local dashboard.

---

## Optional: seed the compliance-gate demo

Skip this unless you're demoing the **Dependency compliance gate**. The gate scans
**dependencies**, not app code, so against the real (clean) manifests it reports
**0 CVEs** — only licence classifications, all PASS. To show it catching real
CVE/licence findings, inject the reversible demo dependencies first:

```bash
# One-time tooling: osv-scanner on PATH (brew install osv-scanner) + Python extras
python -m pip install --upgrade "pip>=25.1"
pip install -e ".[compliance]"
export CURSOR_API_KEY=...   # optional: enables Stage 2 agent triage; unset → verdict-dependent findings downgrade to REVIEW

# Seed install-safe demo deps into the real manifests (borb AGPL → FAIL,
# starlette CVEs → agent-triaged, stem/openpgp LGPL → per-ecosystem licence paths)
python scripts/seed_compliance_demo.py

# Preview locally before the live run
compliance-gate . --format markdown
```

This edits `pyproject.toml` and regenerates `frontend/package-lock.json`. Committing
the seeded manifests on a branch makes the **Dependency compliance gate (advisory)**
check surface those findings on the PR (a watched-path change). **Always revert with
`--undo` in [Post-demo cleanup](#post-demo-cleanup)** so `git status` returns clean.

---

## Pre-demo reset (~5 min before)

Do this so the bug trigger is deterministic.

> **Precondition — the bug must be present in the code.** With the API running, check
> `curl -s -o /dev/null -w "%{http_code}" "http://localhost:8000/api/stats?status=reviewed"`.
> If it returns **`200`**, the agent's fix is on `main` and the demo bug is missing —
> run `./scripts/reseed-demo-bug.sh` (see [Prepare for next demo run](#prepare-for-next-demo-run))
> before proceeding, then re-check for **`500`**. The DB reset below only makes the trigger
> deterministic; it does **not** reintroduce the code bug.

```bash
# Repo root, venv active
lsof -ti tcp:8000 | xargs kill 2>/dev/null
lsof -ti tcp:5173 | xargs kill 2>/dev/null
lsof -ti tcp:8787 | xargs kill 2>/dev/null

rm -f feedback.db
# Optional: clean audit chain for a fresh dashboard
rm -f audit-log.jsonl
python scripts/seed.py

# Terminal 1 — API (Sentry on)
uvicorn app.main:app --reload --port 8000 --env-file .env

# Terminal 2 — UI
cd frontend && npm run dev

# Terminal 3 — Runlayer local replica + append-only audit dashboard
.venv/bin/uvicorn runlayer_replica.server:app --port 8787

# Terminal 4 — GitHub webhooks via Smee → replica
./scripts/start-smee.sh
```

**Verify baseline:** open http://localhost:5173 — 4 items, all **new**, inbox shows `0% reviewed`.

| Check | Expected |
|-------|----------|
| `curl -s http://localhost:8000/api/stats` | `{"total":4,"reviewed":0,"percent_reviewed":0}` |
| `curl -s -o /dev/null -w "%{http_code}" "http://localhost:8000/api/stats?status=reviewed"` | `500` |
| http://localhost:8787 | Runlayer replica viewer loads |
| Smee terminal | Relaying `SMEE_CHANNEL_URL` → `http://localhost:8787/api/v1/webhooks/github` |

> If `feedback.db` is not reset, or items were already marked reviewed, the **Reviewed** filter may not crash. Always reset + seed before the demo.
---

## Dry-run results (local, 2026-06-30)

| Step | Status | Notes |
|------|--------|-------|
| Seeded bug (`/api/stats` + UI `% reviewed`) | **PASS** | `app/services.py` `get_stats()` unguarded divide |
| Fresh DB + seed → Reviewed filter → 500 | **PASS** | `curl .../api/stats?status=reviewed` → HTTP 500 |
| Stack trace points at `get_stats` line 50 | **PASS** | `ZeroDivisionError: division by zero` in uvicorn log |
| Backend + frontend tests | **PASS** | `pytest` 16 passed; `npm run test` 27 passed |
| Sentry event from stats bug | **VERIFY** | Confirm new issue in Sentry UI after triggering in browser |
| Sentry MCP from Agent | **VERIFY** | MCP timed out in automated check — confirm in Cursor Settings → MCP |
| Slack emoji → Linear issue | **VERIFY** | Manual: post + react in demo channel |
| Assign Linear issue → Cursor | **VERIFY** | Manual: assignee **Cursor**; check [Cloud Agents dashboard](https://cursor.com/dashboard/cloud-agents) |
| Cloud Agent opens PR | **VERIFY** | Needs GitHub connected + `[repo=jonpoulter/feedback-inbox]` or default repo |
| Bugbot on PR | **VERIFY** | Enable in Cursor dashboard for this repo |
| Human merge → Linear Done + Slack | **VERIFY** | PR body `Fixes ENG-XXX`; Linear GitHub + Slack apps configured |

---

## Live demo script (~30 min)

### Beat 1 — Show the broken product (2 min)

1. Open **http://localhost:5173** (seeded inbox, 4 new items).
2. Say: *"Team added a '% reviewed' stat for triage."*
3. Click **Reviewed** in the status filter bar.
4. **Expected:** error banner in UI; network tab shows `GET /api/stats?status=reviewed` → **500**; list may be empty.

**Talk track:** *"Filtering to reviewed items shouldn't take down the inbox — but it does."*

---

### Beat 2 — Production signal in Sentry (3 min)

1. Open **Sentry → Issues** (project: feedback-inbox).
2. Find **`ZeroDivisionError`** on transaction **`/api/stats`** (environment: `demo`).
3. Copy **issue permalink** and short ID (e.g. `FEEDBACK-INBOX-N`).
4. Optional: run **Seer** root-cause from Sentry UI or via Agent + Sentry MCP.

**Talk track:** *"This isn't a mock — it's a real unhandled exception from the running app."*

---

### Beat 3 — Report in Slack → Linear (3 min)

1. In the demo Slack channel, post (paste real Sentry link):

   ```
   Inbox crashes when I filter to Reviewed — nothing loads.
   Sentry: <paste permalink>
   [repo=jonpoulter/feedback-inbox]
   ```

2. React with the configured **emoji** to create a Linear issue in **Demo Backend**.

**Expected:** Linear issue created with Slack text + link in description.

**Talk track:** *"Support intake stays in Slack; work is tracked in Linear."*

---

### Beat 4 — Delegate to Cursor Cloud Agent (2 min)

1. Open the new Linear issue.
2. Set assignee to **Cursor** (or comment `@Cursor fix the divide-by-zero in inbox stats when the filtered set is empty; add a test; open a PR with Fixes ENG-XXX`).
3. Open [cursor.com/dashboard/cloud-agents](https://cursor.com/dashboard/cloud-agents) — confirm a run started.

**Expected:** Status comment on the Linear issue; agent run visible in dashboard.

**If blocked:** check GitHub integration, default repo, API usage headroom, on-demand spend setting.

---

### Beat 5 — Agent diagnoses + fixes (8 min)

Watch the Cloud Agent (dashboard or Linear updates):

1. Reads ticket + Sentry context (permalink in issue, or Sentry MCP).
2. Writes **failing test** for empty filtered stats (RED).
3. Fixes `get_stats`: `percent_reviewed = round(reviewed / total * 100) if total else 0` (GREEN).
4. Runs `pytest` and `cd frontend && npm run test`.
5. Opens **PR** with `Fixes ENG-XXX` in description.

**Expected fix locations:**
- `app/services.py` — guard `total == 0`
- `tests/test_api.py` — assert 200 with `percent_reviewed: 0` for empty set

**Optional (local IDE hooks):** If you also drive a short Cursor Agent turn in this repo during the wait, open **http://localhost:8787** — hooks in [`.cursor/hooks.json`](../.cursor/hooks.json) append prompt / shell / file-edit / completion events to the local audit log. Cloud Agents do **not** fire all of those IDE hooks; see [context/runlayer-audit-demo.md](../context/runlayer-audit-demo.md).

---

### Beat 6 — CI + Bugbot + audit trail (5 min)

1. Open the PR on GitHub.
2. Wait for **CI** (backend + frontend jobs green).
3. Show **Bugbot** review comment on the PR.
4. Open **http://localhost:8787** — GitHub events (PR, checks, reviews, workflow runs) should appear via Smee → `POST /api/v1/webhooks/github` on the replica (append-only `audit-log.jsonl`).

**Talk track:** *"Automated review before a human merges — and an append-only audit trail of the PR lifecycle, not a substitute for Sentry."*

---

### Beat 7 — Human in the loop (3 min)

1. Review the diff (one-line guard + test).
2. Approve and **merge** to `main` (branch protection if enabled).
3. Glance at **http://localhost:8787** again for merge / workflow events from GitHub (via Smee).

**Expected:** GitHub merge; CI on `main` green; dashboard shows the corresponding webhook events.

---

### Beat 8 — Close the loop (3 min)

1. **Linear:** issue moves to **Done** (magic word `Fixes ENG-XXX` in PR).
2. **Slack:** Linear app posts status update in channel.
3. **Sentry:** resolve the issue (UI or MCP `update_issue`).
4. **Product:** sync local `main`, restart API, reset DB + seed, click **Reviewed** — should show `0% reviewed`, no error.

   ```bash
   git fetch origin
   git status   # compares to last-fetched origin/main — may say "up to date" even when GitHub is ahead
   git pull origin main
   ```

   > **`git status` alone is misleading** after an agent merge — it does not contact GitHub until you `git fetch`. Always fetch first.

**Talk track:** *"Ticket → telemetry → agent → PR → CI → review → merge → stakeholders notified."*

---

## Prepare for next demo run

After Beat 8, `main` contains the agent's fix. Re-seed the demo bug on GitHub so the next Cloud Agent run can diagnose and fix it again.

> **Heads-up — the critical-bugs automation will react to the seed.** Pushing the
> bug to `main` triggers the Cursor Cloud **critical-bugs** automation, which opens a
> (draft) `cursor/critical-bug-management-*` fix PR. Branch protection means it can
> only propose a fix via PR — it can't remove the bug from `main` — but pause it
> during prep to avoid noise and an accidental fix-merge, then re-enable for the live run.

1. **Sync** (if not already done in Beat 8):

   ```bash
   git fetch origin && git pull origin main
   ```

   Confirm the fix: Reviewed filter → `0% reviewed`, no error.

2. **Pause the critical-bugs automation** so the seed push doesn't spawn a fix PR:
   Cursor dashboard → **Cloud Agents → Automations** → toggle the **critical-bugs**
   automation **off** (or use the automation's ⋯ menu → *Pause*).

3. **Re-seed the bug** (deterministic script):

   ```bash
   ./scripts/reseed-demo-bug.sh --commit --push
   ```

   Add `--pull` to fetch and pull before reseeding. The script runs `scripts/reseed_demo_bug.py` (intent-based transforms, not a git patch), runs `pytest`, and optionally commits and pushes. There is no pytest for the crash — verify via curl/UI below.

4. **Close and delete any auto-generated fix PR.** If the automation fired before you
   paused it (or on an earlier run), close its PR and delete the branch so it doesn't
   linger or get merged:

   ```bash
   # find any open critical-bugs PRs
   gh pr list --state open --json number,headRefName \
     --jq '.[] | select(.headRefName | startswith("cursor/critical-bug-management"))'
   # close one and delete its branch (repeat per PR number)
   gh pr close <number> --delete-branch
   ```

   This is safe: the fix was never merged, so `main` keeps the seeded bug.

5. **Verify bug is back:**

   | Check | Expected |
   |-------|----------|
   | `pytest` | all pass (CI green on broken `main` is OK — no crash test in suite) |
   | `curl -s -o /dev/null -w "%{http_code}" "http://localhost:8000/api/stats?status=reviewed"` | `500` (API running) |

6. **Re-enable the critical-bugs automation** before the live demo (reverse of step 2),
   so the demo's trigger (Sentry → Linear → assignee **Cursor**) produces a fresh agent run.
   Leave it paused only if you intend to drive the fix entirely by the manual trigger.

7. Run **Pre-demo reset** below before the live demo.

---

## Integration troubleshooting

| Symptom | Likely cause | Fix |
|---------|----------------|-----|
| Reviewed filter works (no crash) | Stale DB or items already reviewed | `rm feedback.db && python scripts/seed.py` |
| No Sentry event | API started without `--env-file .env` | Restart with env file; trigger again |
| Slack reaction does nothing | Linear app not in channel | `/invite @Linear` in channel |
| Assign to Cursor does nothing | Linear↔Cursor not linked / no Cloud Agent setup | Dashboard → Integrations |
| Agent runs but no PR | GitHub not connected or wrong repo | Default repo or `[repo=...]` on issue |
| Agent can't reach Sentry | Cloud Agent MCP OAuth / network | Embed stack trace + permalink in Linear issue |
| CI fails on agent PR | Missing test update or lint | Agent should run `pytest` before push |
| `git status` says up to date but GitHub shows merged PR | Stale `origin/main` ref (no fetch since merge) | `git fetch origin` then `git pull origin main` |
| Dashboard empty / no Cursor hook events | Replica down or missing Runlayer env | Start `:8787`; set `RUNLAYER_*` in `.env` (see one-time setup) |
| No GitHub events in viewer | Smee not running or webhook misconfigured | `./scripts/start-smee.sh`; confirm GitHub webhook URL = `SMEE_CHANNEL_URL` |
| Hooks fail-open (agent works, no log) | Expected if replica/SDK misconfigured | Check replica logs; events are dropped, not blocking |

---

## Post-demo cleanup

- Resolve or ignore test Sentry issues from rehearsal.
- Close/delete throwaway Linear issues and test PRs.
- Do **not** commit with `/debug/` routes or live DSN in tracked files.
- Optional: `rm -f audit-log.jsonl` for a clean Runlayer chain on the next run.
- If you seeded the compliance-gate demo: `python scripts/seed_compliance_demo.py --undo` (reverts the manifests; leaves `git status` clean).
- Re-seed the demo bug for the next run (see **Prepare for next demo run** above).
