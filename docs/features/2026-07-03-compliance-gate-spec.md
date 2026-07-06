# Compliance Gate (scanner + Cursor SDK agent fan-out) — Specification

> **Status:** Approved
> **Date:** 2026-07-03
> **Owner:** Project owner

## Problem statement

Dependency compliance has two hard parts that deterministic scanners cannot
solve alone. A scanner can tell you *what* is present — "this dependency has
CVE-X" or "this dependency is under licence Y" — but not whether it *matters to
us*: is the vulnerable code path actually reachable in our production usage, and
does this licence obligation actually trigger given how we ship? Answering those
questions today is manual, inconsistent, and unaudited.

We want a CI-triggerable gate that (1) runs cheap deterministic scanners to find
candidates, (2) uses Cursor Python SDK agents to assess the contextual questions
the scanner can't, and (3) reconciles every verdict against a version-controlled
policy to pass/fail the build — for the feedback-inbox project itself. This also
serves as a demonstration of the Cursor Python SDK driving a conditional,
per-finding agent pipeline (the part that genuinely needs code, not a static
automation).

## Success criteria

Measurable outcomes that define "done". Each item must be verifiable.

- [ ] Running `python compliance_gate.py .` (or `compliance-gate .`) scans this repo's real dependencies via `osv-scanner` for both CVEs and licences (`--licenses`). osv-scanner cannot read `pyproject.toml`, so the Python side scans a pip-generated `pylock.toml` (PEP 751, via `pip lock -e .`); the npm side scans `frontend/package-lock.json`. (`--call-analysis` supports only go/rust in osv-scanner v2, so reachability comes from the agent, not the scanner.)
- [ ] The gate exits `0` on pass, and non-zero on gate FAIL; distinct exit codes for SDK startup failure (`CursorAgentError`), agent run error (`result.status == "error"`), and policy FAIL.
- [ ] `parse_scanner_output()` tolerates the osv-scanner JSON shape of the installed version (v1/v2 keys), verified against captured fixtures.
- [ ] `pre_filter()` decides deterministic cases without spending tokens: `allowed`-licence → PASS; strong-network-copyleft (AGPL/SSPL) → FAIL; GPL/LGPL under a `saas` ecosystem → dormant PASS. All CVEs, GPL/LGPL under a `distributed` ecosystem, and `review`/unknown licences are routed to an agent.
- [ ] Each agent-gated finding spawns one throwaway `Agent.prompt(mode="plan", local=...)` reading the real repo; the agent returns the enumerated verdict contract (CVE: `reachability` + `scope`; licence: `obligation_triggers`; all: `confidence` + `rationale`). Unparseable/out-of-enum responses coerce to needs-review, never a silent pass.
- [ ] For CVEs judged `reachable`/`likely_reachable`, the agent additionally returns a concise `mitigation` strategy (e.g. upgrade-to-fixed-version, config hardening); it is advisory — surfaced in the report, never changes the policy verdict.
- [ ] `policy.decide()` applies fixed precedence `ignore_when → fail_when → review_when → default_action`; a dev-only CRITICAL is ignored, not failed.
- [ ] Per-ecosystem `distribution_model` observably changes verdicts: a copyleft dependency yields a different result under `python: saas` vs `npm: distributed`.
- [ ] The gate reports, for the run: each finding's verdict + rationale (plus `mitigation` for reachable CVEs) and the `policy_version` / `last_reviewed` from `policy.yaml`. (Token totals are not reported — the installed `cursor-sdk` `RunResult` exposes no usage, and per decision token capture is out of scope.)
- [ ] Demo determinism: after seeding, the gate produces a deterministic licence FAIL (AGPL/SSPL via `borb`), an agent-gated frontend LGPL decision (`openpgp`), and CVEs on a genuinely-used dependency (`starlette==0.47.1`, in FastAPI's request path) that the agent downgrades to PASS/REVIEW because the vulnerable multipart/Range code paths are unreachable in this JSON-only app; any CVE it judges reachable carries a mitigation.
- [ ] `scripts/seed_compliance_demo.py` seeds and (with `--undo`) fully reverts the demo dependencies in the real manifests idempotently; existing `pip install -e ".[dev]"`, `npm ci`, `pytest`, and `npm run test` stay green in both states.
- [ ] Deterministic unit tests (pytest) cover `parse_scanner_output`, `pre_filter` routing, and `policy.decide` (precedence, per-ecosystem distribution_model, AGPL hard-FAIL, SPDX OR/AND/WITH expressions, UNKNOWN severity, confidence-floor downgrade) and gate aggregation/exit-codes with a mocked agent — the real SDK is never called in tests.
- [ ] A new advisory GitHub Actions workflow runs the gate; it is not a required check, and skips Stage 2 with a clear message when `CURSOR_API_KEY` is absent.

## Scope

### In scope

- `compliance/` package (in-repo, extraction-ready): `scanner.py`, `agent.py`, `policy.py`, `gate.py`, `policy.yaml`, `__init__.py`.
- Root `compliance_gate.py` shim + `compliance-gate` console entry point (`[project.scripts]`).
- `compliance` optional-deps extra (`pyyaml`, `cursor-sdk`) in `pyproject.toml`.
- `scripts/seed_compliance_demo.py` — reversible, idempotent demo seeder into the real manifests.
- `.github/workflows/compliance-gate.yml` — advisory workflow (`workflow_dispatch` + dependency-manifest `paths`).
- pytest suite with captured osv-scanner fixtures; mocked agent.
- Docs: this spec, the plan doc, and README/AGENTS updates.

### Out of scope

- Making the gate a required/branch-protection check (documented one-switch upgrade, not enabled).
- Batching the licence lane into a single agent (documented production scale path; not built — one agent per finding now).
- Cloud/self-hosted-pool runtime (documented one-parameter swap in `run_cursor_agent()`; local runtime is used).
- Hard sandboxing of the triage agent (`sandbox_options` / hooks noted as an upgrade path; `mode="plan"` used).
- Any change to the feedback-inbox application behaviour, data model, or existing CI jobs.
- Auto-remediation (opening PRs to bump deps); the gate only reports and gates.

## Constraints

- Backend Python 3.11+; `cursor-sdk` requires Python 3.10+. Seeded demo dependency versions must install cleanly on Python 3.11 / Node 20 so existing CI stays green (note: `PyYAML==5.3.1` is a poor Python CVE pick — can fail to build on 3.11).
- `compliance/` imports nothing from `app/` (extraction invariant).
- `policy.yaml` is external input via a `--policy` flag (default `compliance/policy.yaml`), not hard-wired.
- Local SDK runtime; `CURSOR_API_KEY` must be a user or service-account key (not Team Admin). Always pass `api_key` explicitly.
- No debug-only routes, endpoints, or committed secrets (`.cursor/rules/debug-instrumentation-cleanup.mdc`).
- The gate is a defensible engineering heuristic, not a legal ruling; ambiguous cases must land in REVIEW for a human, never silently auto-decided.

## Licence trigger model (domain rules)

A licence name is not an obligation; whether it triggers depends on family +
per-ecosystem `distribution_model` + how the component is incorporated. This
model must be documented in `policy.yaml`'s header comments.

- **GPL** — triggers on distribution of a derivative work. Under a `saas` ecosystem (no binary conveyed) it is dormant → deterministic PASS. Under a `distributed` ecosystem (npm bundle shipped to browsers) it is live → agent-gated ("bundled-and-shipped vs dev/build-only").
- **LGPL** — triggers mainly on modification or static linking. Dormant under `saas`, agent-gated under `distributed`.
- **AGPL / SSPL** — network interaction is the trigger, so `saas` triggers it → pre-decided hard FAIL, any ecosystem, never reaches the agent.
- **Direct vs transitive is a hint, not the verdict** — a transitively-pulled copyleft component actually incorporated into what we ship/host can still trigger; a dep only in a dev/build path does not. The real question is incorporation + reachability.

## Fan-out granularity

One throwaway agent per finding, uniformly (CVE and licence). Preserves
isolation, parallelism, a clean per-dependency audit trail, and safe
one-verdict-per-run parsing. **Scale path (documented, not built):** at
production scale, batch the licence lane into a single agent returning a
per-dependency verdict array (CVEs stay per-finding).

## Data-residency caveat

The runtime flag controls only where the agent loop and filesystem access
execute. Inference always runs on Cursor-hosted Composer, so the context the
agent reasons over transits to Cursor even on a self-hosted pool. "Our
code/secrets stay in our network" is accurate; "nothing leaves our boundary" is
not. Privacy Mode / data-retention terms — not the runtime flag — govern what
Cursor does with that context; confirm with Cursor before any real rollout.

## Open questions

| # | Question | Answer | Resolved |
|---|----------|--------|----------|
| 1 | CI integration model? | Separate advisory workflow (`workflow_dispatch` + manifest paths); FAIL exits non-zero but is not a required check | ☑ |
| 2 | Finding source? | Reversible seed into the real manifests (mirrors `reseed_demo_bug.py`), install-safe versions | ☑ |
| 3 | Scan scope? | Both Python (`pyproject.toml`) and npm (`frontend/package-lock.json`) — the repo itself, no separate demo project | ☑ |
| 4 | How is the deterministic FAIL guaranteed? | Seeded AGPL/SSPL licence finding (pre-decided hard FAIL, code-independent) | ☑ |
| 5 | `distribution_model` shape? | Per-ecosystem (`python: saas`, `npm: distributed`) so the agent has a genuine frontend licence job | ☑ |
| 6 | Packaging? | In-repo, extraction-ready (`compliance/` decoupled from `app/`, console entry, external `policy.yaml`) | ☑ |
| 7 | Agent fan-out granularity? | One agent per finding now; batched-licence is the documented scale path | ☑ |
| 8 | Exact AGPL/GPL/LGPL/CVE packages + versions + SPDX ids? | Python: `borb==3.0.8` (AGPL-3.0-or-later, FAIL), `stem==1.8.2` (LGPL-3.0, dormant PASS), `starlette==0.47.1` (used-but-unreachable CVEs: CVE-2025-54121/62727 multipart+Range, plus reachable-candidate CVE-2026-48710 Host-header). npm: `openpgp@6.3.1` (LGPL-3.0+, agent-gated). Note `LGPL-3.0+` deprecated-SPDX form must normalise to `-or-later` in the parser | ☑ |
| 9 | Does the installed `cursor-sdk` local bridge need Node present in CI? | Confirm at implementation; workflow installs Node 20 defensively | ☐ |
| 10 | osv-scanner JSON key differences (v1 vs v2)? | Installed v2.4.0. Shape: `results[].packages[]` with `package{name,version,ecosystem}`, `licenses` (SPDX list, needs `--licenses`), `vulnerabilities[]`, and npm-only `dependency_groups` (e.g. `["dev"]`). osv-scanner has no `pyproject.toml` extractor (open upstream #1244) → Python scans `pylock.toml`/`uv.lock`. Fixtures captured to `tests/fixtures/osv_python.json` + `osv_npm.json` | ☑ |

## Assumptions

- `feedback-inbox` is hosted SaaS for its Python backend and ships its React frontend bundle to browsers (a `distributed` ecosystem) — the basis for the per-ecosystem `distribution_model`.
- Serving client-side JS to a browser constitutes distribution for copyleft purposes.
- Token cost at demo scale (a handful of findings) is negligible; per-finding fan-out is acceptable.
- The existing `ci.yml` backend/frontend jobs remain the blocking checks; the compliance gate is additive and advisory.

## References

- [AGENTS.md](../../AGENTS.md) — stack, commands, API surface, Cursor Cloud/Sentry notes
- [.cursor/rules/feature-sdlc.mdc](../../.cursor/rules/feature-sdlc.mdc) — required workflow
- [.cursor/rules/debug-instrumentation-cleanup.mdc](../../.cursor/rules/debug-instrumentation-cleanup.mdc) — no debug artifacts
- [scripts/reseed_demo_bug.py](../../scripts/reseed_demo_bug.py) — idempotent seed-script pattern to mirror
- Cursor Python SDK docs — https://cursor.com/docs/sdk/python (verified against installed `cursor-sdk`: `AgentOptions(mode="plan")`, `Agent.prompt(msg, AgentOptions(...))`, `RunResult.status`/`.result`/`.id`; **`RunResult` has no `usage`/`total_tokens`** — token usage only streams via `TurnEndedUpdate.usage`, so one-shot `Agent.prompt` cannot report it)
- OSV advisories (demo drivers): `starlette==0.47.1` CVEs — unreachable multipart/Range (`CVE-2025-54121`, `CVE-2025-62727`) vs reachable-candidate Host-header (`CVE-2026-48710`)
- Working plan: `~/.cursor/plans/compliance-gate-sdk_c018b300.plan.md`; to be mirrored to `docs/features/2026-07-03-compliance-gate-plan.md` (Phase 2)
