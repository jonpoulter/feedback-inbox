# Compliance gate — technical learnings

## 2026-07-03 — osv-scanner (v2.4.0) + Python locking

- **No `pyproject.toml` support.** osv-scanner has no extractor for `pyproject.toml`
  (`could not determine extractor suitable to this file`); upstream #1244 is open.
  Python must be scanned via a lockfile: supported are `uv.lock`, `poetry.lock`,
  `pdm.lock`, `Pipfile.lock`, `requirements.txt`, and `pylock.toml` (PEP 751,
  added in osv-scanner v2.3.3).
- **Chosen approach: pip-native `pylock.toml`.** This repo builds with hatchling +
  pip (not uv), so we generate the PEP 751 lock with pip itself:
  `python -m pip lock -e . -o pylock.toml`. Requires **pip >= 25.1** (`pip lock`
  landed then; repo dev env was on 24.2). `pylock.toml` is **gitignored** and
  regenerated at scan time — not committed — to avoid lock drift.
- **`pip lock -e .` locks prod deps only** (excludes `[dev]`/`[compliance]` extras)
  → 23 packages vs 35 from `uv lock` (which locks everything). Good: the gate sees
  the production surface.

## osv-scanner JSON shape (v2.4.0)

- `results[].packages[]`, each: `package{name,version,ecosystem}`,
  `licenses` (SPDX string list — only populated when `--licenses=<allowlist>` is
  passed), `vulnerabilities[]`, and (npm only) `dependency_groups` e.g. `["dev"]`.
- `--all-packages` emits packages with no findings too.
- `--call-analysis` supports only **go/rust**, not Python/npm → reachability is the
  agent's job, not the scanner's.
- Scanner **exit code is 1** whenever vulns or licence violations are found; the
  gate must parse JSON and ignore the process exit code.

## Demo dependencies (seeded by `scripts/seed_compliance_demo.py`)

| Ecosystem | Package | SPDX / CVE | Expected verdict |
|-----------|---------|------------|------------------|
| python (saas) | `borb==3.0.8` | AGPL-3.0-or-later | network-copyleft hard FAIL |
| python (saas) | `stem==1.8.2` | LGPL-3.0 | reciprocal, dormant PASS |
| python (saas) | `starlette==0.47.1` | CVE-2025-54121/62727 (multipart/Range), CVE-2026-48710 (Host) | used-but-unreachable → downgrade; reachable → mitigation |
| npm (distributed) | `openpgp@6.3.1` | LGPL-3.0+ | reciprocal, agent-gated |

- `borb`/`stem` have no transitive deps → install-safe; `pip install -e ".[dev]"`
  stays green when seeded.
- **`starlette` is the "used-but-unreachable" CVE demo.** It is FastAPI's ASGI core
  (on every request), but this app is JSON-only (no `UploadFile`/`Form`/`request.form`/
  `StaticFiles`/`FileResponse` anywhere in `app/`), so the multipart + Range CVEs are
  not reachable. `starlette==0.47.1` satisfies fastapi's `starlette>=0.46.0` pin, so
  install stays green; the real tree otherwise resolves the patched `starlette 1.3.1`.
  Replaced the earlier `lodash` pick, which was never imported (trivially unreachable).

## Agent mitigation (advisory)

- `AgentVerdict.mitigation: Optional[str]` — populated by the agent only for
  reachable/likely_reachable CVEs. It is **advisory**: surfaced in the gate report,
  never an input to `policy.decide` (a reachable CRITICAL still FAILs; the mitigation
  just rides along). Adding the field is backward-compatible (defaults to `None`).
- **`LGPL-3.0+` (openpgp) is a deprecated SPDX form.** The policy `reciprocal` set
  lists `LGPL-3.0`/`-only`/`-or-later` but not `+`. The Task 4 parser must
  normalise a trailing `+` to `-or-later` (e.g. `GPL-2.0+` -> `GPL-2.0-or-later`)
  before classification, or the licence falls through to `unknown`/review.

## Scanner parse + pre-filter (Task 4)

- **CVEs come from `groups[]`, not `vulnerabilities[]`.** osv-scanner v2 dedupes
  aliased advisories into package-level `groups[]`, each with `ids`, `aliases`, and
  a numeric `max_severity` (CVSS base score as a string, e.g. `"7.5"`). `parse_scanner_output`
  emits **one CVE `Finding` per group**, preferring the `CVE-…` alias as the id and
  storing `max_severity` as `cvss` with `severity=None` — severity bucketing stays in
  `policy` (single source of truth for thresholds). A `vulnerabilities[]` fallback
  exists for v1-shaped JSON.
- **PYSEC vuln entries have `severity: null`** at the vuln level; the CVSS score is
  only reliably found on the package's `groups[].max_severity`. This is why we parse
  groups rather than per-vuln severity vectors.
- **`pip lock -e .` excludes the project itself**, so no spurious `feedback-inbox`
  UNKNOWN-licence finding appears. `package.ecosystem` is `PyPI`/`npm` → mapped to
  `python`/`npm`.
- **`pre_filter` routes to the agent only when `decide` depends on the verdict:**
  every CVE, plus reciprocal (GPL/LGPL) licences under a `distributed` ecosystem.
  Everything else is pre-decided via `decide(finding, None, policy)` — allowed→PASS,
  network-copyleft→FAIL, reciprocal-under-saas→dormant PASS, review/unknown→REVIEW.
  Review/unknown are deliberately **not** sent to an agent: `decide` ignores the
  verdict for them, so an agent call cannot change the outcome (token waste). Tests
  assert `pre_decided[i].outcome == decide(finding, None, policy)` and full partition.
- **`dependency_groups` (npm dev/prod) is intentionally not mapped onto `Finding`.**
  No current outcome depends on it (licence decisions ignore scope; the only CVEs are
  prod-scoped Python), and the agent already sees the manifests to judge scope. Adding
  an unused field would be bloat — revisit if deterministic dev-CVE suppression is wanted.

## Cursor SDK agent runner (Task 5)

- **Installed `cursor-sdk` `RunResult` has no `usage`/`total_tokens`.** Fields are
  `id, agent_id, status, result, model, duration_ms, git, created_at`. Token usage
  only appears in the **stream** (`TokenDeltaUpdate.tokens`, `TurnEndedUpdate.usage`),
  which the one-shot `Agent.prompt` (= `create → send → wait`, events discarded)
  never surfaces. The earlier plan/spec assumption `result.usage.total_tokens` was
  wrong. **Decision: token capture is out of scope** — so `run_cursor_agent` uses the
  simple `Agent.prompt` and returns just an `AgentVerdict`. (If tokens are ever
  needed, switch to `Agent.create` + `agent.send` + drain `run.events()` for
  `TurnEndedUpdate.usage`, then `run.wait()`.)
- **Verified SDK surface:** `AgentOptions(model, api_key, local, cloud, mode, ...)`
  where `mode: Optional[Literal["agent","plan"]]`; `LocalAgentOptions(cwd=...)`;
  `Agent.prompt(message, AgentOptions(...))`. `mode="plan"` keeps the agent
  read-only (assessment, no edits).
- **Two failure modes, two exit codes:** `cursor_sdk.CursorAgentError` = run never
  started (auth/config/network) → propagate → gate exit 1. `result.status ==
  "error"` = run started, failed mid-flight → raise `AgentRunError` → gate exit 2.
- **Lazy SDK import.** `from cursor_sdk import ...` lives *inside* `run_cursor_agent`,
  not at module top, so importing `compliance.agent` for `AgentVerdict`/`parse_verdict`
  never requires the optional `cursor-sdk` dep (keeps policy/parser tests runnable
  under a bare `.[dev]` install).
- **Strict parser = never a silent PASS.** `parse_verdict` (the text fallback, see
  below) extracts the first JSON object (tolerating prose + ```` ```json ```` fences).
  Decisive field must be valid or it returns `AgentVerdict.needs_review`: CVE
  `reachability` must be in-enum; licence `obligation_triggers` must be a real bool.
  Non-decisive fields degrade safely — invalid `scope` → `prod`, invalid/absent
  `confidence` → `low` (so a fail-worthy verdict can't clear the policy confidence
  floor on a garbled reply). `mitigation` is kept only when reachability ∈ {reachable,
  likely_reachable}.

## Structured agent output via CustomTool (2026-07-03, refines Task 5)

- **Problem:** a real smoke run had ~50% of agent calls return no parseable JSON
  (`needs_review: "no JSON object in agent response"`) — the free-text scrape in
  `parse_verdict`/`_extract_json` is brittle against reasoning prose. The core
  compliance logic (false-positive CVE suppression) worked; only the transport was flaky.
- **Fix: agent reports via a `submit_verdict` custom tool, not free text.** The tool's
  `input_schema` is generated from a **Pydantic** model (`CveVerdictModel` /
  `LicenceVerdictModel`, `model_json_schema()`), so the schema (enums inline, decisive
  field `required`, defaulted fields optional) is advertised to the model. The SDK passes
  the model's chosen args to `_VerdictCapture.execute(args, ctx)`, which **validates with
  Pydantic** (`model_validate`) and stashes an `AgentVerdict`. A `ValidationError` inside
  `execute` is *not* caught — the SDK returns it to the agent as a failed tool call, so it
  **self-corrects and retries** instead of us accepting garbage.
- **SDK surface:** `LocalAgentOptions(cwd=..., custom_tools={"submit_verdict": CustomTool(
  execute, description, input_schema=<dict>)})`. `custom_tools` is `Mapping[str, CustomTool]`;
  `execute` is `Callable[[Mapping[str,Any], CustomToolContext], Any]`. Works with the
  one-shot `Agent.prompt(mode="plan")` (tool calls aren't file edits, so plan mode allows them).
- **Fallback chain (still never a silent PASS):** tool call → if the agent finished
  without calling it, `parse_verdict(result.result)` scrapes any printed JSON → else
  `AgentVerdict.needs_review`. So `parse_verdict` is retained as a secondary path.
- **Pydantic is a base dep** (via FastAPI), so importing `compliance.agent` for the models
  needs no extra install; only `cursor_sdk` stays lazy-imported inside `run_cursor_agent`.
- **Tests:** the models, generated `_input_schema`, and `_VerdictCapture` are unit-tested
  with no live SDK — valid args populate the verdict, mitigation drops when not reachable,
  optional fields default, and invalid enum / missing required field raise `ValidationError`
  (proving the agent-retry path). The live tool round-trip is still only exercised by smoke.

## Gate orchestration (Task 6)

- **Three layers for testability:** `evaluate` is pure aggregation over
  already-collected findings and takes an **injected** `agent_runner`, so the whole
  reconciliation is tested with a `FakeAgent` and no live SDK. `run_gate` is the I/O
  layer (load policy → scan → evaluate → print → exit code). `main` only parses argv
  and reads `CURSOR_API_KEY`. Tests monkeypatch `gate.run_scanner` / `gate.run_cursor_agent`.
- **Exit codes:** `0` pass (no FAIL), `1` `CursorAgentError` (run never started —
  caught via a *lazy* import so `gate` stays importable without `cursor-sdk`), `2`
  `AgentRunError` (run failed mid-flight), `3` at least one FAIL. **REVIEW is advisory
  — it does not fail the gate** (exit stays 0); it's surfaced prominently in the report.
- **Graceful Stage-2 skip:** when `CURSOR_API_KEY` is unset, `evaluate` does not call
  the agent; verdict-dependent findings fall back to `decide(finding, None, policy)`,
  which sends CVEs and reciprocal-distributed licences to REVIEW (never a silent PASS).
  `GateReport.stage2_skipped` flags this and the report prints a NOTE.
- **Progress vs report on separate streams.** Progress lines (Stage 1 scan, pre-filter
  split, per-finding `Stage 2 [i/N] pkg id …` then `→ OUTCOME (summary)`) go to **stderr**
  via an optional `progress` callback; the report is the sole artifact on **stdout**.
  `evaluate(progress=...)` defaults to a no-op (keeps it pure/quiet under test);
  `run_gate` defaults it to `_stderr`. For deeper SDK/bridge tracing, layer on
  `CURSOR_SDK_LOG=debug` (SDK logs to stderr too).
- **Report** (`render_report`) groups findings FAIL → REVIEW → PASS, prints
  `policy_version`/`last_reviewed`, and shows the agent `rationale`/`confidence` +
  `mitigation` for agent-assessed findings. This is the demo's money shot: AGPL→FAIL,
  likely-reachable CVE→REVIEW+mitigation, unreachable CVE→PASS (false positive
  suppressed), dormant LGPL→PASS.

## Advisory CI workflow (Task 7)

- `.github/workflows/compliance-gate.yml`: `on: workflow_dispatch` + `pull_request`.
  The job starts for every PR to `main`, then skips in-job only when the diff cannot
  affect dependency inventory, policy, or source-code reachability. Watched paths are
  `pyproject.toml`, `frontend/package-lock.json`, `compliance/**`, `app/**`, and
  `frontend/src/**`. Advisory — `permissions: contents: read`, not a required check;
  a FAIL still exits non-zero.
- **osv-scanner install:** download the pinned v2.4.0 release binary
  `osv-scanner_linux_amd64` and `sudo install -m 0755` it to `/usr/local/bin`
  (`run_scanner` calls the bare `osv-scanner` name). Asset naming is
  `osv-scanner_linux_amd64` (no version in the filename).
- **pip upgrade required:** `python -m pip install --upgrade "pip>=25.1"` before
  `pip install -e ".[compliance]"` so `pip lock` (PEP 751) is available.
- **No `setup-node`:** osv-scanner reads the committed `package-lock.json`; the gate
  never runs `npm`. Node would be unused.
- **Secret in `if`:** GitHub does not allow `secrets.*` directly in a step `if`.
  Map it to a job-scope `env: CURSOR_API_KEY: ${{ secrets.CURSOR_API_KEY }}` and test
  `if: ${{ env.CURSOR_API_KEY == '' }}`. That job env also feeds the gate step, whose
  own graceful skip turns verdict-dependent findings into REVIEW when the key is empty.
- **Verify with actionlint** (v1.7.12) — it also runs shellcheck over `run:` blocks.
  PyYAML parses the `on:` key as boolean `True` (YAML 1.1), so a shape check must read
  `d.get("on", d.get(True))`.

## Report storage — Option A: job summary + artifact (2026-07-03)

- The gate prints `render_report` to stdout only. The `Run compliance gate` step now
  captures it with `set -o pipefail; python compliance_gate.py . | tee "$report"` —
  `pipefail` is required so `tee` doesn't mask a non-zero gate exit (FAIL=3). The report
  filename (`compliance-report-<date>-<sha>.txt`) is exported via `$GITHUB_OUTPUT`
  (`id: gate` → `steps.gate.outputs.report`) so later steps reference it.
- **Two `if: always()` steps** publish evidence even when the gate FAILs: one appends the
  report (fenced) + provenance (commit SHA, run URL, osv-scanner version) to
  `$GITHUB_STEP_SUMMARY`; the other `actions/upload-artifact@v4` uploads the file
  (`retention-days: 90`, `if-no-files-found: warn`).
- **90-day cap:** Actions artifacts/logs are NOT a durable audit trail — for long-term
  history, promote to git-committed JSON or object storage (Object Lock) later. That would
  also want a `--format json` addition to `gate.main` (data already lives in `GateReport`;
  only `render_report` is text).
- `compliance-report-*.{txt,md,json}` is gitignored so local runs can't accidentally commit it.

## Report formats: `--format [text|markdown|json]` (2026-07-03)

- **Agent-gated vs deterministic** is `FindingResult.verdict is not None` (exposed as
  `.agent_gated`). Deterministic findings now also carry `.reason` (policy rationale from
  `_deterministic_reason`) and `.collapsible` (permissive allowlisted PASS), populated in
  `evaluate` via `_deterministic_result`. This required no new scan data — just labelling.
- **Deterministic findings are all licences whenever Stage 2 runs** (`_needs_agent` routes
  *every* CVE to the agent). CVEs only appear deterministically when `CURSOR_API_KEY` is
  unset (Stage-2 skip → conservative REVIEW); the renderers handle that case too.
- **`render_markdown`** (triage-first): `## Agent-gated findings` → `### CVEs` (Package, CVE,
  CVSS, Reachability, Outcome, Confidence, Mitigation, Rationale) and `### Licences` (Package,
  Licence, Ecosystem, Obligation triggers, Outcome, Confidence, Rationale); then
  `## Deterministic findings` reusing the licence identity columns + a `Reason` column, with
  **permissive allowlisted PASS folded** into one `- **Permissive / allowlisted licences:** N
  dependencies — PASS (…)` line. Collapse rule: `family == allowed and outcome PASS`. Non-PASS
  or copyleft/unknown always get their own row (surfaces borb AGPL FAIL, stem+certifi LGPL/MPL
  dormant PASS, and any CC-BY-4.0/unknown REVIEW). Cells escape `|` and newlines.
- **`render_json`** keeps the *full* finding list (no collapsing) for audit/queries: per-finding
  `decision_path` (`agent`/`deterministic`), `outcome`, `reason` (deterministic) or nested
  `verdict` (agent), plus top-level `gate_result`/`exit_code`/`counts`/`stage2_skipped`. Kept
  deterministic (no timestamp) so tests can assert on it; CI adds commit/run provenance.
- **`licence_family`** is a new public wrapper over `policy._classify_licence` so the reporter
  can explain deterministic outcomes without importing a private symbol.
- **CLI/CI:** `--format` (default `text`, so plain-text default is unchanged) routes via
  `_RENDERERS`. The CI gate step now runs `--format markdown` once, `tee`s to a `.md`, and the
  `if: always()` summary step appends that Markdown (unfenced) to `$GITHUB_STEP_SUMMARY` with a
  provenance blockquote; the artifact is the `.md`. Single run — no double agent fan-out.

## Policy v1.1.0 tuning + reachable-CVE demo (2026-07-03)

- **Allowlist widened** (`policy.yaml` → `licenses.allowed`): added `MIT-0`, `PSF-2.0`,
  `CC0-1.0`, `BlueOak-1.0.0` (permissive / public-domain-equivalent). Moves `mdn-data`
  (CC0), `lru-cache` (BlueOak), `typing-extensions` (PSF-2.0) and MIT-0 packages from
  REVIEW → PASS, trimming REVIEW noise.
- **MPL-2.0 / EPL-2.0 / CDDL-1.0 moved from the flat `review:` list into
  `restricted.reciprocal`.** The old flat `review` family returned REVIEW *irrespective
  of distribution model* (checked before the saas-dormant branch, never agent-routed).
  As file-level weak copyleft, their obligation triggers on **distribution**, so modelling
  them as `reciprocal` gives the correct saas=dormant / distributed=agent-gated behaviour:
  `certifi` (MPL, python/saas) → dormant **PASS**; the same licence under npm/distributed
  is agent-gated. `review:` is now `[]` (kept as a seam for "human-review regardless of
  shipping model"). `policy_version` bumped `1.0.0` → `1.1.0`.
- **Reachable-CVE demo (`app/main.py::require_trusted_origin`).** Added a global FastAPI
  dependency that makes a security decision from the **reconstructed `request.url`** —
  reads `request.url.hostname` (the exact sink for CVE-2026-54282) and gates `/api/admin`
  on `request.url.path` (the sink for CVE-2026-48710). This flips those two **MEDIUM**
  starlette CVEs from `not_reachable`→PASS to reachable → **REVIEW + mitigation** (MEDIUM +
  reachable matches `review_when`, not `fail_when`, so it's advisory — the demo's goal is
  mitigation advice, not an outright fail). The other starlette CVEs (multipart/Range/
  form/StaticFiles/HTTPEndpoint) stay unreachable — no `Form`/`UploadFile`/`FileResponse`/
  `StaticFiles`/`HTTPEndpoint` was added.
- **Test-safety:** `_TRUSTED_HOSTS` defaults to `localhost,127.0.0.1,testserver` (env
  `TRUSTED_HOSTS` overrides). `testserver` is Starlette `TestClient`'s default host, so the
  existing API suite stays green; `test_untrusted_host_is_rejected` sends `Host: evil.example`
  → 403. The guard is deliberately the documented anti-pattern (trusting client-controlled
  `request.url`); comment says to use the raw ASGI scope path + server-side Host allowlist in
  real code.

## Transient SDK-bridge auth-token startup bug + retry (2026-07-03)

- **Symptom (intermittent):** a Stage-2 run aborts on the *first* finding with
  `CursorAgentError: Bridge exited before discovery with status 1: cursor-sdk-bridge
  failed: Error: Missing value for --tool-callback-auth-token`. Not a `CURSOR_API_KEY`
  problem — the key was set and Stage 2 clearly started (the progress line printed).
- **Root cause (vendored SDK):** `_bridge.py` launches a fresh bridge per
  `Agent.prompt` and passes `--tool-callback-auth-token <token>` where the token is
  `secrets.token_urlsafe(32)` (`_tool_callback.py::_new_auth_token`). The bridge's arg
  parser (`_vendor/bridge/dist/bin/cursor-sdk-bridge.js::takeValue`) rejects **any value
  starting with `-`** as a missing value. base64url tokens start with `-` ~1/64 of the
  time, so each launch has ~1.5% chance to die at startup; with 8 findings per run that's
  ~12% per run, and the gate's exit-1 on `CursorAgentError` kills all 8. Store-callback
  tokens (`--store-callback-auth-token`) share the bug when a store handler is present.
- **Mitigation (ours): bounded retry of only this transient class.**
  `run_cursor_agent` now loops `_MAX_AGENT_ATTEMPTS=3` over `_prompt_agent_once` (the
  extracted single-attempt `Agent.prompt`), retrying **only** when
  `_is_retryable_bridge_error(err)` is true: `err` is a `cursor_sdk.CursorAgentError`
  *and* its message matches `Missing value for --\S*callback-auth-token`. A fresh launch
  draws a new token, so 3 attempts drops per-finding failure to ~(1/64)³ ≈ 4e-6. Genuine
  startup failures (bad key/network) and mid-flight `AgentRunError`s are **not** retried —
  they surface on the first occurrence (exit 1 / exit 2 unchanged). Each retry logs a
  `[compliance-gate] bridge failed to start … retrying` line to stderr.
- **Upstream:** this is a `cursor-sdk` bug (the bridge should accept `--flag=value` or not
  treat token values as flags). Revisit removing the retry once a fixed SDK ships. Tests in
  `test_compliance_agent.py` cover the predicate (tool/store token = retryable; other
  `CursorAgentError` / look-alike `RuntimeError` = not) and the loop (retry-then-succeed,
  give-up-after-max re-raises, non-transient + `AgentRunError` fail fast) via a
  monkeypatched `_prompt_agent_once` — no live SDK needed.

## Reversible seeding

- Seed edits `pyproject.toml` + `frontend/package.json` via exact-substring
  inserts (idempotent) and regenerates `frontend/package-lock.json` with
  `npm install --package-lock-only`. `--undo` removes the inserts and regenerates.
- Verified: seed -> `--undo` leaves `git diff` byte-clean on
  `pyproject.toml` / `package.json` / `package-lock.json`. Watch out for the
  `stem` substring inside `[build-system]` when grepping for residue.
