# Compliance Gate — Implementation Plan

> **For agents:** Follow phases in dependency order. Parallel lanes may run concurrently only where noted.
> **Spec:** [2026-07-03-compliance-gate-spec.md](2026-07-03-compliance-gate-spec.md)
> **Status:** Draft

## Goal

Build a CI-triggerable, two-stage dependency-compliance gate for feedback-inbox: `osv-scanner` finds candidates, one Cursor SDK agent per surviving finding assesses contextual reachability/obligation, and `policy.py` reconciles verdicts against a per-ecosystem `policy.yaml` to pass/fail the build.

## Architecture

A new in-repo, extraction-ready `compliance/` package (imports nothing from `app/`) that shells `osv-scanner` against the repo's real manifests, pre-filters deterministic cases, fans out one `Agent.prompt(mode="plan", local=...)` per agent-gated finding, and gates against `policy.yaml`. A root `compliance_gate.py` shim and a `compliance-gate` console script share `compliance.gate:main`. Demo findings are seeded reversibly into the real `pyproject.toml`/`frontend` manifests by `scripts/seed_compliance_demo.py` (mirrors `scripts/reseed_demo_bug.py`). The gate runs in a new advisory GitHub Actions workflow; the existing `ci.yml` and the app are untouched.

## Dependency graph

```mermaid
flowchart TD
  T1["T1 Scaffold + deps"] --> T2["T2 Seed script + capture fixtures"]
  T1 --> T3["T3 Agent-verdict contract + policy (TDD)"]
  T2 --> T4["T4 Scanner parse + pre_filter (TDD)"]
  T3 --> T4
  T3 --> T5["T5 Agent runner"]
  T4 --> T6["T6 Gate orchestration + CLI (TDD, mocked agent)"]
  T5 --> T6
  T6 --> T7["T7 Advisory CI workflow"]
  T6 --> T8["T8 Docs"]
```

| Lane | Tasks | Can run in parallel with |
|------|-------|--------------------------|
| A | T3 (contract + policy) | T2 (seed + fixtures) after T1 |
| B | T2 (seed + fixtures) | T3 |
| C | T4 → T5 → T6 → T7/T8 | serial after A+B converge |

## Reuse checklist (anti-bloat)

- [ ] Mirror `[scripts/reseed_demo_bug.py](../../scripts/reseed_demo_bug.py)` idempotent-transform pattern for the seed script; do not invent a new seeding style.
- [ ] Reuse the existing `[tests/conftest.py](../../tests/conftest.py)` pytest setup; add compliance tests under `tests/` alongside `test_api.py` / `test_services.py`.
- [ ] `compliance/` is self-contained — no imports from `app/`; `policy.yaml` is external input via `--policy`.
- [ ] New dependencies (`pyyaml`, `cursor-sdk`) live only in the opt-in `compliance` extra, justified in the spec; core app deps unchanged.
- [ ] Define the enumerated verdict contract once (in `agent.py`) and import it in `policy.py`; do not duplicate the enums.

---

## Task 1: Scaffold package + dependencies

**Files:**
- Create: `compliance/__init__.py`, `compliance/gate.py` (stub `main`), `compliance/scanner.py` (stub), `compliance/agent.py` (stub), `compliance/policy.py` (stub), `compliance_gate.py` (root shim)
- Modify: `[pyproject.toml](../../pyproject.toml)`

**Depends on:** none

- [ ] Add `[project.optional-dependencies] compliance = ["pyyaml>=6", "cursor-sdk>=0.1.6"]`.
- [ ] Add `[project.scripts] compliance-gate = "compliance.gate:main"`.
- [ ] Add `compliance` to `[tool.hatch.build.targets.wheel] packages` and ensure ruff lints `compliance/` and `scripts/`.
- [ ] Root `compliance_gate.py`: argparse `[path=.]` + `--policy=compliance/policy.yaml`; delegate to `compliance.gate:main`; `sys.exit(main(...))`.

**Verify:** `pip install -e ".[compliance,dev]"` succeeds; `python compliance_gate.py --help` and `compliance-gate --help` run; `ruff check .` clean.

---

## Task 2: Seed script + captured scanner fixtures

**Files:**
- Create: `scripts/seed_compliance_demo.py`, `tests/fixtures/osv_cve.json`, `tests/fixtures/osv_licenses.json`
- Modify (via script, reversible): `[pyproject.toml](../../pyproject.toml)`, `frontend/package.json`, `frontend/package-lock.json`

**Depends on:** Task 1
**Parallel with:** Task 3

- [x] Install `osv-scanner` locally (v2.4.0). Resolved open questions 8/10: osv-scanner has **no `pyproject.toml` extractor** → Python scans a pip-generated `pylock.toml` (PEP 751, `pip lock -e .`, needs pip>=25.1); `--call-analysis` is go/rust-only.
- [x] Write idempotent `seed_compliance_demo.py` with `--undo`: pins `borb==3.0.8` (AGPL-3.0-or-later, deterministic FAIL), `stem==1.8.2` (LGPL-3.0, dormant PASS) and `starlette==0.47.1` (used-but-unreachable CVEs) into `pyproject.toml`; `openpgp@6.3.1` (LGPL-3.0+, agent-gated) into `frontend/package.json`; regenerates `package-lock.json`. `pylock.toml` is gitignored/regenerated at scan time.
- [x] Confirm `pip install -e ".[dev]"`, `npm ci`, `pytest`, `npm run test` stay green in both seeded and unseeded states; `--undo` leaves `git status` byte-clean.
- [x] Run `osv-scanner` (CVE + licences) against the seeded repo; capture JSON to `tests/fixtures/osv_python.json` + `osv_npm.json`.

**Verify:** `python scripts/seed_compliance_demo.py` then `--undo` leaves `git status` clean; `pytest` + `npm run test` green in both states.

---

## Task 3: Agent-verdict contract + policy (TDD)

**Files:**
- Create: `compliance/policy.yaml`, `tests/test_compliance_policy.py`
- Modify: `compliance/agent.py` (verdict enums/dataclasses), `compliance/policy.py`

**Depends on:** Task 1
**Parallel with:** Task 2

- [ ] RED: `test_compliance_policy.py` covering precedence (`ignore→fail→review→default`; dev-only CRITICAL ignored), per-ecosystem `distribution_model` (python=saas dormant PASS vs npm=distributed agent-gated), AGPL/SSPL hard FAIL, SPDX `OR`/`AND`/`WITH` parsing, `UNKNOWN` severity → review, confidence-floor downgrade.
- [x] Define the enumerated verdict contract in `agent.py`: CVE `reachability`∈{reachable,likely_reachable,unclear,not_reachable} + `scope`∈{prod,dev,test,build}; licence `obligation_triggers: bool`; all: `confidence`∈{high,medium,low} + `rationale`; plus advisory `mitigation` (populated only for reachable CVEs, never changes the verdict). Shared `Finding`/`Outcome` live in `compliance/models.py` (avoids a policy↔scanner cycle).
- [ ] Author `policy.yaml`: `policy_version`, `last_reviewed`, per-ecosystem `distribution_model: {python: saas, npm: distributed}`, licence families (`allowed`/`review`/`restricted`, `unknown_action`), CVE `fail_when`/`review_when`/`ignore_when`/`default_action`, plus header comments documenting the licence trigger model + heuristic-not-legal caveat.
- [ ] Implement `load_policy`, `Policy`, `decide(finding, verdict, policy)` with the ordered precedence and per-ecosystem logic.

**Verify:** `pytest tests/test_compliance_policy.py -v`

---

## Task 4: Scanner parse + pre-filter (TDD)

**Files:**
- Create: `tests/test_compliance_scanner.py`
- Modify: `compliance/scanner.py`

**Depends on:** Task 2 (fixtures), Task 3 (Policy, Finding types)

- [x] RED: `test_compliance_scanner.py` — `parse_scanner_output` normalizes the captured fixtures into `Finding`s; `pre_filter` routing: allowed→pre-PASS, AGPL/SSPL→pre-FAIL, GPL/LGPL under saas→dormant pre-PASS, GPL/LGPL under distributed + all CVEs→needs_agent.
- [x] Implement `run_scanner(target)`: generate the Python lock (`pip lock -e . -o pylock.toml`) then shell `osv-scanner scan source --format json --all-packages --licenses=<allowlist>` once per lockfile (`pylock.toml`, `frontend/package-lock.json`); parse JSON **ignoring osv-scanner's exit code** (it exits 1 on any finding). `parse_scanner_output(raw)` → `Finding` (one licence finding/package with deprecated SPDX `+` → `-or-later`; one CVE finding per deduplicated `groups[]` entry, carrying `max_severity` as CVSS — severity bucketing left to `policy`); `pre_filter(findings, policy)` → (`pre_decided`, `needs_agent`). No `--call-analysis` (go/rust-only).

**Routing refinement (implemented):** `pre_filter` sends a finding to Stage 2 **only when `decide` actually depends on the agent verdict** — i.e. every CVE, and reciprocal (GPL/LGPL) licences under a `distributed` ecosystem. Review/unknown licences are pre-decided REVIEW (no verdict can override them in `decide`), so routing them to an agent would waste tokens. Guarantee: each pre-decided outcome equals `decide(finding, None, policy)` (asserted in tests). npm `dependency_groups` scope is left to the agent (which inspects the manifests); it is not mapped onto `Finding` because no current outcome depends on it and adding an unused field would be bloat.

**Verify:** `pytest tests/test_compliance_scanner.py -v`

---

## Task 5: Agent runner

**Files:**
- Modify: `compliance/agent.py`

**Depends on:** Task 3 (verdict contract)

- [x] Implement `run_cursor_agent(finding, cwd, api_key) -> AgentVerdict`: `Agent.prompt(prompt, AgentOptions(api_key=..., model="composer-2.5", mode="plan", local=LocalAgentOptions(cwd=...)))`; prompt demands the enumerated verdict JSON, including a `mitigation` string when a CVE is reachable/likely_reachable; strict `parse_verdict` with `AgentVerdict.needs_review` fallback (invalid/missing decisive field, malformed JSON, or garbled confidence → never a silent PASS); let `CursorAgentError` (startup) propagate, raise `AgentRunError` on `result.status == "error"` (run failure). Single seam for local↔cloud runtime choice. **Token capture dropped** — the installed `cursor-sdk` `RunResult` exposes no `usage`/`total_tokens` (see context), and per decision it is not needed.

**Verify (done):** `ruff check compliance/agent.py` clean; `pytest tests/test_compliance_agent.py -v` (12 pure-parser/prompt tests, no live SDK) green.

**Verify:** `ruff check compliance/agent.py` (behavior exercised via mocked gate tests in Task 6; real SDK not called in unit tests).

---

## Task 6: Gate orchestration + CLI (TDD, mocked agent)

**Files:**
- Create: `tests/test_compliance_gate.py`
- Modify: `compliance/gate.py`, `compliance_gate.py`

**Depends on:** Tasks 4, 5

- [x] RED: `test_compliance_gate.py` with a mocked `run_cursor_agent` — aggregation (pre_decided + agent verdicts vs policy), exit codes (`0` pass, `1` `CursorAgentError`, `2` `AgentRunError`, `3` gate FAIL), report includes `policy_version`/`last_reviewed` + `mitigation` text for reachable CVEs, graceful Stage-2 skip when `CURSOR_API_KEY` absent.
- [x] Implement the pipeline as three layers: `evaluate(findings, policy, *, cwd, api_key, agent_runner) -> GateReport` (pure aggregation, injected runner), `run_gate(target, policy_path, *, api_key, scanner=, agent_runner=) -> int` (load policy → scan → evaluate → print report → map SDK failures to exit codes), and `main(argv)` (parse argv, read `CURSOR_API_KEY`). `REVIEW` is advisory (exit 0); only a `FAIL` yields exit 3.

**Verify (done):** `pytest tests/test_compliance_gate.py -v` (12 tests) green; full `pytest` 79 passed; `ruff check .` clean.

---

## Task 7: Advisory CI workflow

**Files:**
- Create: `.github/workflows/compliance-gate.yml`

**Depends on:** Task 6

- [x] `on: workflow_dispatch` + `pull_request` with `paths: [pyproject.toml, frontend/package-lock.json, compliance/**]`.
- [x] Steps: checkout → setup Python 3.11 → `pip install --upgrade "pip>=25.1"` (for PEP 751 `pip lock`) → `pip install -e ".[compliance]"` → install pinned `osv-scanner` v2.4.0 binary (`osv-scanner_linux_amd64` via `install -m 0755`) → `python compliance_gate.py .`, with `CURSOR_API_KEY` mapped from `secrets` at job scope.
- [x] Not a required check (`permissions: contents: read`; no branch-protection gate); FAIL still exits non-zero. Emits a `::notice::` and relies on the gate's graceful Stage-2 skip when `CURSOR_API_KEY` is empty.

**Refinement:** **No `setup-node` step.** `run_scanner` reads the committed `frontend/package-lock.json` directly and never invokes `npm`; only Python + the `osv-scanner` binary are required, so a Node toolchain would be dead weight.

**Verify (done):** `actionlint` 1.7.12 clean (incl. its shellcheck pass on `run:` scripts); YAML shape check confirms triggers/paths/steps. Live `workflow_dispatch` dry-run deferred to post-merge (needs the workflow on the default branch).

---

## Task 8: Docs

**Files:**
- Modify: `[README.md](../../README.md)`, `[AGENTS.md](../../AGENTS.md)`

**Depends on:** Task 6

- [ ] README: how to install (`osv-scanner`, `.[compliance]`, `CURSOR_API_KEY`), seed, run (`compliance-gate .`), and `--undo`.
- [ ] AGENTS.md: note the compliance gate, its env var, the advisory workflow, and the per-ecosystem policy; add `compliance/` to key paths.

**Verify:** links resolve; commands match implemented CLI.

---

## Verification (pre-PR)

| Check | Command / action |
|-------|------------------|
| Compliance unit tests | `pytest tests/test_compliance_*.py -v` |
| Full backend tests | `pytest` (repo root) |
| Backend lint | `ruff check .` |
| Frontend tests (isolation) | `npm run test` (in `frontend/`) — green seeded and unseeded |
| Seed reversibility | `python scripts/seed_compliance_demo.py` / `--undo` → `git status` clean |
| Smoke | See `docs/features/2026-07-03-compliance-gate-smoke.md` (Phase 5): seed → `python compliance_gate.py .` with `CURSOR_API_KEY` → licence FAIL + CVE downgrades + exit code → `--undo` |

## Doc updates required

- [ ] `README.md` — compliance gate quick start.
- [ ] `AGENTS.md` — gate overview, env var, workflow, key paths.
- [ ] Append learnings to `context/` as they surface (Phase 8 consolidates).
