# Cursor 101 Demo — Live Runbook

~30-minute live script for **brand-new Cursor users**. Teaches the IDE loop (navigate → edit with AI → verify → small change), then hands off to the Agentic SDLC (201) demo.

**Repo:** `jonpoulter/feedback-inbox`  
**Audience:** people who have never (or barely) used Cursor  
**Framing:** *101 = you and Cursor in the editor. 201 = Cursor in your team’s production workflow (Agents Window / Cloud Agents).*

**Next demo:** [demo-runbook.md](demo-runbook.md) (Sentry → Slack → Linear → Cloud Agent → Bugbot → merge, plus Runlayer audit dashboard on :8787 and GitHub events via Smee).

---

## What this demo is / is not

| In scope (101) | Out of scope (save for 201) |
|----------------|-----------------------------|
| Tab, Cmd/Ctrl+K, Agent panel, `@` context | Agents Window live demo, Cloud Agents, Bugbot |
| [AGENTS.md](../AGENTS.md) as project memory | Slack emoji → Linear |
| One small frontend change + verify in browser | Sentry MCP deep dive |
| Rules / skills **teaser** only | Reseeding the `/api/stats` crash |
| AI-first landscape (plugin / CLI / Cursor) — talk track | Runlayer audit viewer, compliance gate |

Do **not** trigger the divide-by-zero crash in 101. Keep a healthy seeded inbox (bug fixed, or simply don’t click **Reviewed** if you reseeded for a same-day 201).

---

## Pre-demo checklist (~5 min)

```bash
# Repo root
lsof -ti tcp:8000 | xargs kill 2>/dev/null
lsof -ti tcp:5173 | xargs kill 2>/dev/null

rm -f feedback.db
.venv/bin/python scripts/seed.py

# Terminal 1 — API (Sentry env optional for 101)
.venv/bin/uvicorn app.main:app --reload --port 8000

# Terminal 2 — UI
cd frontend && npm run dev
```

| Check | Expected |
|-------|----------|
| http://localhost:5173 | 4 items, all **new** |
| Cursor | This repo open; Agent panel available |
| Integrations | Slack / Linear / Sentry MCP **not** required |

Optional: create a throwaway branch so cleanup is easy:

```bash
git checkout -b demo/cursor-101
```

---

## Live script (~30 min)

Stage-manager checklist below. For spoken lines, jump to [Presenter script (word-for-word)](#presenter-script-word-for-word).

```mermaid
flowchart LR
  intro[Opening_and_modes] --> tab[Tab]
  tab --> inline[CmdK_inline]
  inline --> chat[Agent_chat]
  chat --> context[At_mentions_and_rules]
  context --> feature[Small_feature_end_to_end]
  feature --> handoff[Tee_up_201]
```

### Opening — Landscape (~45–60 sec)

**Steps**

1. Frame 101 vs 201.
2. Three cockpits (one breath each):
   - **AI plugin** — chat bolted onto a normal editor; AI beside the workflow.
   - **CLI agent** (e.g. Claude Code) — agent in the terminal; strong for headless/SSH/scripted loops.
   - **Cursor** — AI-first **editor** (index + Tab + Cmd+K + Agent panel) **and** **Agents Window / Cloud Agents** for parallel, remote, unattended work.
3. Lock the demo: *101 stays in the editor.* Batch/remote/Cloud Agents → 201.

**Expected:** Audience hears plugin vs CLI vs Cursor without a bake-off.

**Talk track:** *“Plugin: AI beside the editor. CLI agent: AI in the terminal. Cursor: AI inside the edit/verify loop — and the same product can also run agents in the cloud. Today we stay in the editor.”*

---

### Beat 0 — Orientation (4 min)

**Steps**

1. Show the layout: editor, **Agent panel** (mission control), integrated terminal, browser (or separate window on `:5173`). Name **Agents Window** once as the multi-agent / cloud ops surface — do **not** open it today.
2. Split **modes** vs **editor AI** (open the mode picker):
   - **Agent panel modes** (picker / Shift+Tab): **Ask** (read-only), **Agent** (edit + commands), **Plan** (approach first, then build), **Debug** (runtime evidence). 101 demos Ask + Agent; name Plan/Debug only.
   - **Editor AI** (not in the picker): **Tab** (ghost-text / next-edit), **Cmd/Ctrl+K** (inline edit on a selection).
   - Optional: open Agent panel with **Cmd+I** / **Ctrl+I**.
3. Open [AGENTS.md](../AGENTS.md): stack, ports, test commands — project memory that complements the codebase index.

**Expected:** Audience can name Ask vs Agent, that Plan/Debug exist, and that Tab / Cmd+K live in the editor — not in the mode picker.

**Talk track:** *“Cursor is an AI-first editor — VS Code with an agent that already knows this repo. AGENTS.md is how we tell it once.”*

---

### Beat 1 — Tab (4 min)

**Steps**

1. Open a small, safe file — e.g. [`frontend/src/components/StatusFilterBar.tsx`](../frontend/src/components/StatusFilterBar.tsx) or a comment near copy in [`App.tsx`](../frontend/src/App.tsx).
2. Start typing a natural continuation (label, comment, or simple helper).
3. Accept ghost text with **Tab**; show a multi-line suggestion once if it appears.
4. Reject once (Esc / keep typing) so people see they stay in control.

**Expected:** At least one accepted Tab completion that matches project style.

**Talk track:** *“Editor-native AI first — autocomplete that knows your codebase, not just the current file. Then we open mission control.”*

---

### Beat 2 — Inline edit Cmd/Ctrl+K (5 min)

**Steps**

1. In [`frontend/src/App.tsx`](../frontend/src/App.tsx), select the header subtitle (e.g. `Submit, filter, and review team feedback.`).
2. **Cmd+K** (Mac) / **Ctrl+K** (Windows/Linux).
3. Prompt: *“Make this clearer for first-time users; keep tone professional.”*
4. Accept or reject; refresh http://localhost:5173.

**Expected:** Visible copy change in the running UI.

**Talk track:** *“Surgical change — no chat thread needed.”*

---

### Beat 3 — Agent chat + @ context (6 min)

**Steps**

1. Start a **new** Ask (preferred) or Agent chat — mission control for high-level questions.
2. Say briefly: opening a project **indexes** the codebase into a semantic map (files, functions, relationships), so broader questions become useful.
3. Prompt: *“How does status filtering work end-to-end? Start from the UI.”*
4. Show `@` mentions on `frontend/src/App.tsx` and `app/services.py` (or let the agent find them — then point at the `@` UI). Name **`@Web`** once as optional external context — do not live-demo unless time.
5. Follow-up (still no edits): *“Where would I add a new status?”*

**Expected:** Clear path UI → API query → `list_items` / `get_stats` in services.

**Talk track:** *“The index is the map; @ is how you aim it. You steer with context; the agent maps the stack.”*

---

### Beat 4 — Small end-to-end change (10 min)

> **Note:** A filtered empty state already exists (`No feedback matches these filters.` in `FeedbackList`). Do **not** ask the agent to “add an empty state” — it will look like a no-op. Use the task below (or the time-box fallback).  
> **If over time:** drop concept asides first, then fall back to Ask-only below.

**Recommended task — item count in the inbox panel**

Prompt:

> When the inbox is not loading and not in an error state, show a short line above the list like “Showing N items” (use the current filtered `items.length`). Reuse existing muted styles. Update or add a frontend test if there’s an obvious place. Don’t change the API.

**Steps**

1. Run the prompt in **Agent** mode — high-level goal; agent plans steps, edits, can run commands; on failure it can read the error and retry (pair programmer with oversight).
2. Skim the **diff** as edits land — reject/restore anything you don’t want. Expect touches under `frontend/src/` only. Tease multi-file capability (e.g. REST → GraphQL across client/server/routes) but keep today’s task frontend-only.
3. Refresh the browser; change filters and confirm the count updates.
4. Optional: `cd frontend && npm run test` (or let the agent run it).

**Expected:** Count visible and correct for All / New / category filters.

**Talk track:** *“Daily loop: intent → edit → verify. AI proposes in the diff; you approve. Same loop scales to multi-file — today we keep it small.”*

**Fallback if time is short (Ask-only, ~3 min)**

- Ask: *“Explain `get_stats` in `app/services.py`. What happens when the filtered set is empty?”*
- Foreshadow 201: *“When that guard is missing in production, you get a real Sentry issue — that’s the next demo.”*
- No code change.

---

### Beat 5 — Rules / skills teaser (2 min)

**Steps**

1. Open [`.cursor/rules/feature-sdlc.mdc`](../.cursor/rules/feature-sdlc.mdc) — Spec → Plan → TDD → smoke → PR.
2. Bridge: product **Plan** mode is “review the approach before build”; this repo’s rule forces the same idea for real features.
3. Glance at [`.cursor/skills/`](../.cursor/skills/) — named workflows the agent can follow.

**Expected:** Audience understands bigger features get a forced process; 101 does not run full SDLC.

**Talk track:** *“For a one-line copy tweak we just did Agent. For a real feature, Plan mode — and this repo’s rules — make the agent write a spec first.”*

---

### Beat 6 — Handoff to 201 (3 min)

**Steps**

1. Cliffhanger: *“What happens when this ships and production throws?”*
2. Name the chain (don’t live-demo unless continuing into 201): Sentry issue → Slack → Linear → Cursor **Cloud Agent** (Agents Window) → PR → Bugbot → human merge.
3. Callback: 101 was the **editor cockpit**; 201 is batch/remote / Cloud Agents in the team workflow — different surfaces, same product family.
4. Point at [demo-runbook.md](demo-runbook.md).

**Talk track:** *“101 was you driving Cursor in the IDE. 201 is Cursor inside your team’s production workflow — telemetry to PR.”*

### Back-to-back with 201

If 101 and 201 run in the same session:

1. Discard or commit 101 demo edits (see cleanup below).
2. Reseed the crash bug: `./scripts/reseed-demo-bug.sh --commit --push` (or pull already-reseeded `main`).
3. Run **Pre-demo reset** in [demo-runbook.md](demo-runbook.md), then start **Beat 1** there (broken product).

---

## Presenter script (word-for-word)

Use this while live. Labels match the beats and steps above.

- **DO** — stage directions (click, type, open)
- **SAY** — spoken lines
- **SHOW** — what the audience should see

### Opening (~45–60 sec)

**DO:** Cursor on this repo; browser on http://localhost:5173 with 4 seeded items visible (picture-in-picture or second screen).

**SAY:** “Welcome to Cursor 101. For the next half hour we’re staying inside the editor — how you navigate, edit, and ship a small change with AI. **101 is you and Cursor in the IDE. 201 is Cursor in your team’s production workflow** — Sentry, tickets, Cloud Agents. We tee that up at the end; we don’t run it today.”

**SAY:** “Quick landscape. Roughly three cockpits. **Plugin** — AI beside a normal editor. **CLI agent** — for example Claude Code — AI in the terminal, great for headless or scripted loops. **Cursor** — an AI-first editor: indexing, Tab, inline edit, and the Agent panel inside the edit/verify loop — and the same product can also run agents in the cloud via **Agents Window**. Today we stay in the editor. Batch, remote, and Cloud Agents are the 201 story.”

**SHOW:** Healthy Feedback Inbox UI; Cursor window ready.

---

### Beat 0 — Orientation (4 min)

#### Beat 0 · Step 1 — Layout tour

**DO:** Point at editor, **Agent panel**, integrated terminal, and the browser on `:5173`. Do not open Agents Window.

**SAY:** “Same familiar editor you’d get from VS Code — but AI is the foundation, not a plugin. On the side is the **Agent panel** — think mission control for high-level goals. There’s also an **Agents Window** for many agents and cloud work; we won’t open it today. Bottom is the terminal — API and UI servers. And here’s the running app: a tiny Feedback Inbox — submit items, filter, mark reviewed.”

**SHOW:** Editor, Agent panel, terminal, and browser visible without hunting.

#### Beat 0 · Step 2 — Modes vs editor AI

**DO:** Open the mode picker so **Ask / Agent / Plan / Debug** are visible. Mention Tab and Cmd+K without using them yet. Optional: note **Cmd+I** / **Ctrl+I** opens the Agent panel; **Shift+Tab** cycles modes.

**SAY:** “Two layers. In the Agent panel, the **mode picker** — **Ask**: read-only Q&A, won’t edit. **Agent**: can edit and run commands. **Plan**: approach first, then build after you approve. **Debug**: tricky bugs with runtime evidence. We’ll use Ask and Agent today; Plan and Debug you just need to know exist. Separately — **not** in that picker — **Tab** is ghost-text autocomplete in the file, and **Cmd+K** — **Ctrl+K** on Windows and Linux — is inline edit on a selection. We’ll use each of those next.”

**SHOW:** Mode picker lists Ask, Agent, Plan, Debug — not Tab.

#### Beat 0 · Step 3 — AGENTS.md

**DO:** Open [`AGENTS.md`](../AGENTS.md); scroll past Overview / Local development / Testing.

**SAY:** “Cursor indexes the repo when you open it. **AGENTS.md** is project memory on top of that — stack, ports, how to run tests — so we don’t re-explain ‘Python FastAPI, React Vite, API on 8000’ every chat. You write it once; every agent session can use it.”

**SHOW:** Stack table and `localhost:8000` / `5173` called out on screen.

---

### Beat 1 — Tab (4 min)

#### Beat 1 · Step 1 — Open a safe file

**DO:** Open [`frontend/src/components/StatusFilterBar.tsx`](../frontend/src/components/StatusFilterBar.tsx) (or a quiet spot in [`App.tsx`](../frontend/src/App.tsx)).

**SAY:** “Editor-native AI first. Tab is autocomplete that knows your codebase, not just the current file. I’ll open a small UI component and start typing something natural.”

**SHOW:** File open in the editor.

#### Beat 1 · Step 2 — Start typing

**DO:** Place the cursor where a short comment, label, or simple continuation makes sense; type a few characters of a natural phrase.

**SAY:** “I’m not finishing the thought myself — I’m giving Tab enough of a hint to predict the next edit.”

**SHOW:** Ghost text appears (gray suggestion).

#### Beat 1 · Step 3 — Accept with Tab

**DO:** Press **Tab** to accept; if a multi-line suggestion appears, accept that once too.

**SAY:** “Tab accepts. Sometimes you get a whole multi-line chunk that matches how this project already writes React.”

**SHOW:** Accepted text that fits local style.

#### Beat 1 · Step 4 — Reject once

**DO:** Trigger another suggestion (or leave one on screen) and press **Esc**, or keep typing over it.

**SAY:** “And you’re always in control — Esc or keep typing and the suggestion goes away. Tab is a collaborator, not autopilot.”

**SHOW:** Suggestion dismissed; file still sensible (undo if the accept was messy).

---

### Beat 2 — Inline edit Cmd/Ctrl+K (5 min)

#### Beat 2 · Step 1 — Select the subtitle

**DO:** In [`frontend/src/App.tsx`](../frontend/src/App.tsx), select the header subtitle string, e.g. `Submit, filter, and review team feedback.`

**SAY:** “Next: surgical edits. I’ll select one visible string in the UI — the header subtitle — and change only that.”

**SHOW:** Selection highlighted in the editor.

#### Beat 2 · Step 2 — Open inline edit

**DO:** Press **Cmd+K** (Mac) or **Ctrl+K** (Windows/Linux).

**SAY:** “Cmd+K — or Ctrl+K — opens inline edit on the selection. No chat thread; just this spot.”

**SHOW:** Inline prompt UI over the selection.

#### Beat 2 · Step 3 — Prompt

**DO:** Type exactly: `Make this clearer for first-time users; keep tone professional.` then submit.

**SAY:** “Short instruction, constraints included: clearer for first-timers, keep the tone professional.”

**SHOW:** Suggested replacement for the string.

#### Beat 2 · Step 4 — Accept and verify in the browser

**DO:** Accept the change; refresh http://localhost:5173 if HMR doesn’t update.

**SAY:** “Accept — and here’s the running app. Surgical change, no chat thread needed. That’s the pattern for tiny copy and refactors.”

**SHOW:** New subtitle visible in the browser.

---

### Beat 3 — Agent chat + @ context (6 min)

#### Beat 3 · Step 1 — New chat

**DO:** Start a **new** Agent panel chat. Prefer **Ask** so nothing edits yet, or Agent with a clear “don’t edit” intent.

**SAY:** “Now mission control — the Agent panel. New thread so we’re not mixing Tab leftovers. I’ll use Ask — or Agent with no edits — to explore how filtering works.”

**SHOW:** Empty new chat ready for a prompt.

#### Beat 3 · Step 2 — Indexing + end-to-end question

**DO:** Send: `How does status filtering work end-to-end? Start from the UI.`

**SAY:** “When we opened this project, Cursor indexed the codebase — a semantic map of files, functions, and relationships. That means we can ask broader questions: not just ‘what does this line do,’ but how a feature works across the stack. I’m asking for the path from the UI down — not ‘rewrite filtering.’”

**SHOW:** Answer that starts at the filter bar / `App.tsx` and moves toward the API.

#### Beat 3 · Step 3 — @ mentions

**DO:** In a follow-up or by editing the prompt, add `@frontend/src/App.tsx` and `@app/services.py` (or click the `@` UI and pick those files). If the agent already found them, still point at the `@` control. Optionally point at `@Web` in the menu — do not fetch unless time.

**SAY:** “**@** aims that map — here, the React app and the Python services layer. You can also pull in **@Web** for docs outside the repo; we won’t need it now. You steer with context; the agent maps the stack. Even when it finds files itself, I want you to know you can pin them.”

**SHOW:** `@` chips or cited files for App and services.

#### Beat 3 · Step 4 — Follow-up, still no edits

**DO:** Send: `Where would I add a new status?` Do **not** ask it to implement.

**SAY:** “Follow-up: where would I add a new status? Still exploration only — we’re not implementing. Look for UI filter options, types, and the backend allow-list.”

**SHOW:** Clear answer covering frontend types/filters and backend status validation — no file writes.

---

### Beat 4 — Small end-to-end change (10 min)

> Reminder: do **not** ask for an empty state — it already exists. Use the item-count task.

#### Beat 4 · Step 1 — Agent prompt (item count)

**DO:** Switch to **Agent** if needed. Paste:

```
When the inbox is not loading and not in an error state, show a short line above the list like “Showing N items” (use the current filtered items.length). Reuse existing muted styles. Update or add a frontend test if there’s an obvious place. Don’t change the API.
```

**SAY:** “This is the agentic loop: high-level goal, then the agent figures out steps, edits files, and can run commands. If something fails, it can read the error and try again — a proactive pair programmer, with us in oversight. Daily pattern: intent → edit → verify. Small visible feature — ‘Showing N items’ — frontend only, don’t touch the API. Constraints keep it from boiling the ocean.”

**SHOW:** Agent starts editing under `frontend/src/`.

#### Beat 4 · Step 2 — Skim the diff

**DO:** Open the diff / review panel; confirm changes stay in `frontend/src/` (components, App, tests).

**SAY:** “Edits land in the **diff** as the agent works — skim and reject anything you don’t want. AI proposes; you approve. Frontend only today. Same loop can coordinate multi-file work — say migrating REST to GraphQL across client, server, and routes — we’re keeping this one panel small on purpose.”

**SHOW:** Diff limited to frontend paths.

#### Beat 4 · Step 3 — Verify in the browser

**DO:** Refresh the UI; click **All** / **New** / a category filter; confirm the count matches the list.

**SAY:** “Browser check: count should match what’s on screen, and it should update when I change filters. Intent, edit, verify.”

**SHOW:** “Showing N items” (or equivalent) correct for each filter.

#### Beat 4 · Step 4 — Optional tests

**DO:** In the terminal: `cd frontend && npm run test` — or ask the agent to run tests.

**SAY:** “If we have a minute, we run the frontend tests. Same loop: don’t ship on vibes alone.”

**SHOW:** Tests pass (or a clear failure you can narrate and skip if time is gone).

#### Beat 4 · Fallback (if under ~3 min left)

**DO:** Skip Steps 1–4. In **Ask**, send: `Explain get_stats in app/services.py. What happens when the filtered set is empty?`

**SAY:** “We’re short on time, so exploration only. When that empty-set guard is missing in production, you get a real Sentry issue — that’s the next demo, Cursor 201. No code change right now.”

**SHOW:** Explanation of `percent_reviewed` / empty filtered set behavior; no edits.

---

### Beat 5 — Rules / skills teaser (2 min)

#### Beat 5 · Step 1 — Feature SDLC rule

**DO:** Open [`.cursor/rules/feature-sdlc.mdc`](../.cursor/rules/feature-sdlc.mdc); highlight Spec → Plan → TDD → execute → smoke → review → PR.

**SAY:** “For a one-line copy tweak we just used Agent. For a real feature, **Plan** mode in the product is ‘review the approach before you build.’ This repo goes further — rules force Spec, Plan, TDD, then implementation. Guardrails in `.cursor/rules`, always on.”

**SHOW:** Phase list visible on screen.

#### Beat 5 · Step 2 — Skills folder

**DO:** Open [`.cursor/skills/`](../.cursor/skills/) in the file tree; name one example (e.g. `project-feature-sdlc` or `test-driven-development`).

**SAY:** “Skills are named workflows the agent can follow — how to write a plan, how to do TDD here. We’re not running full SDLC in 101; just know it exists when the change gets big.”

**SHOW:** Skills directory listing.

---

### Beat 6 — Handoff to 201 (3 min)

#### Beat 6 · Step 1 — Cliffhanger

**DO:** Leave the inbox UI visible; do **not** click **Reviewed** if the crash bug was reseeded.

**SAY:** “So what happens when this ships and production throws? That’s the story for 201 — we’re not triggering a crash in this session.”

**SHOW:** Stable UI still up.

#### Beat 6 · Step 2 — Name the chain

**DO:** Optionally open a slide or blank note; speak the chain without live Slack/Linear.

**SAY:** “In the advanced demo the loop looks like this: exception shows up in **Sentry**, someone reports it in **Slack**, that becomes a **Linear** ticket, you assign a **Cursor Cloud Agent** — that’s the Agents Window / cloud surface we named at the start — it opens a **PR**, **Bugbot** reviews, a human merges. Telemetry to PR — with people still in the loop.”

**SHOW:** Audience hears the chain once; no live integrations required.

#### Beat 6 · Step 3 — Point at the 201 runbook

**DO:** Open [demo-runbook.md](demo-runbook.md) in the editor.

**SAY:** “The full script lives here — `docs/demo-runbook.md`. 101 was the editor cockpit. 201 is batch and remote — Cloud Agents inside your team’s production workflow. Different surfaces, same product family.”

**SHOW:** 201 runbook title on screen.

---

### Closing (~45 sec)

**SAY:** “That’s Cursor 101: Tab, inline edit, chat with context, one small verified change, and a peek at rules for bigger work. One mindset shift: this isn’t a passive text box — it’s an active environment for solving problems. Communicate goals clearly, partner with the AI, and keep judgment human. It offloads implementation grind toward higher-level design — it doesn’t remove the need for good software design. Speed amplifies good judgment and bad accepts. Questions now — or if we’re continuing today, we reset for 201 and start with a broken product on purpose.”

**DO:** If ending: take Q&A; discard demo edits per [Prepare for next run](#prepare-for-next-run). If continuing: follow [Back-to-back with 201](#back-to-back-with-201).

**SHOW:** Clear end of 101; agenda for 201 only if announced.

---

## Failure table

| Symptom | Likely cause | Fix |
|---------|----------------|-----|
| Tab never suggests | Tab disabled / model quiet | Enable Cursor Tab in settings; type a fuller prefix; try another file |
| Cmd+K does nothing | Wrong keybinding / focus | Focus editor; Mac **Cmd+K**, Win/Linux **Ctrl+K** |
| Mode picker confusing | Looking for Tab as a mode | Tab and Cmd+K are editor AI — not Ask/Agent/Plan/Debug |
| Agent edits too much | Vague prompt | Stop; reject/restore; re-prompt with “frontend only / don’t change API” |
| “Add empty state” does nothing useful | Empty state already shipped | Use Beat 4 item-count task (or Ask-only fallback) |
| Port 8000/5173 busy | Leftover process | `lsof -ti tcp:8000 \| xargs kill` (same for 5173) |
| UI shows old copy | Vite HMR missed | Hard refresh browser |
| Stats crash mid-101 | Bug was reseeded | Don’t click **Reviewed**, or restore guarded `get_stats` before 101 |

---

## Prepare for next run

1. Discard demo edits:

   ```bash
   git status
   git checkout -- frontend/src/   # or discard the demo branch
   ```

2. If you used `demo/cursor-101`: `git checkout main && git branch -D demo/cursor-101`.
3. Leave `feedback.db` seeded and healthy unless you are immediately starting 201 (then follow that runbook’s reseed + reset).
4. Do **not** leave `/debug/` routes or live secrets in tracked files.

---

## Rehearsal checklist (presenter)

- [ ] Time Opening + Beats 1–4 once; trim Beat 4 concept asides if over 10 min
- [ ] Confirm Beat 4 task is still missing on `main` (item count line)
- [ ] Confirm Tab works on your machine/settings
- [ ] Confirm mode picker shows Ask / Agent / Plan / Debug (not Tab)
- [ ] Decide: 101 ends cleanly, or continues into 201 the same hour
- [ ] If continuing: know whether `main` currently has the stats bug or the fix
