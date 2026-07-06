# feedback-inbox

Internal team feedback inbox — submit items, list them, filter by status, and mark as reviewed.

**Stack:** Python 3.11+ (FastAPI, SQLAlchemy, SQLite) and React 18 (Vite, TypeScript).

## Prerequisites

- Python 3.11+
- Node.js and npm

## Quick start

```bash
# Backend (repo root)
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python scripts/seed.py        # optional demo data

cp .env.example .env          # optional: enable Sentry (set SENTRY_DSN)
uvicorn app.main:app --reload --port 8000 --env-file .env

# Frontend (separate terminal)
cd frontend
cp .env.example .env
npm install
npm run dev
```

| Service | URL |
|---------|-----|
| API | http://localhost:8000 (OpenAPI at `/docs`) |
| UI | http://localhost:5173 |

## Compliance gate (optional)

A two-stage dependency-compliance gate: [`osv-scanner`](https://github.com/google/osv-scanner)
finds CVE/licence candidates, Cursor SDK agents assess contextual reachability and
licence obligations, and [`compliance/policy.yaml`](compliance/policy.yaml) decides
pass/fail. It runs as an **advisory** CI check (see
[`.github/workflows/compliance-gate.yml`](.github/workflows/compliance-gate.yml)).

### Install

```bash
# 1. osv-scanner v2.4.0 — download the release binary for your OS/arch
#    (asset name: osv-scanner_<os>_<arch>) and put it on PATH.
#    macOS: `brew install osv-scanner` also works.
#    See https://github.com/google/osv-scanner/releases/tag/v2.4.0

# 2. Python extras (pip >= 25.1 is required for `pip lock`)
python -m pip install --upgrade "pip>=25.1"
pip install -e ".[compliance]"

# 3. Cursor auth for Stage 2 (agent triage). NOT auto-loaded from .env —
#    export it into the shell. Without it, Stage 2 is skipped and
#    verdict-dependent findings conservatively downgrade to REVIEW.
export CURSOR_API_KEY=...
```

### Seed the demo dependencies (reversible)

```bash
python scripts/seed_compliance_demo.py           # inject demo deps into the manifests
python scripts/seed_compliance_demo.py --undo     # remove them (leaves git status clean)
```

### Run

```bash
compliance-gate .                          # console script (installed by .[compliance])
python compliance_gate.py .                # equivalent shim
compliance-gate . --format markdown         # text (default) | markdown | json
compliance-gate . --policy compliance/policy.yaml
```

**Exit codes:** `0` pass · `1` agent never started (auth/config/network) ·
`2` agent run failed mid-flight · `3` policy FAIL. `REVIEW` is advisory and does
**not** fail the gate.

### CI setup (one-time)

The workflow is auto-discovered by GitHub Actions once
[`.github/workflows/compliance-gate.yml`](.github/workflows/compliance-gate.yml) is on
the **default branch (`main`)** — there's nothing to "install". It runs on
`workflow_dispatch` (Actions tab) and on pull requests that touch `pyproject.toml`,
`frontend/package-lock.json`, or `compliance/**`. Two manual repo settings complete it:

1. **Add the Cursor API key secret (enables Stage 2).** GitHub → **Settings → Secrets and
   variables → Actions → New repository secret**: name `CURSOR_API_KEY`, value = your key.
   The workflow maps it via `env: CURSOR_API_KEY: ${{ secrets.CURSOR_API_KEY }}`. Without
   it the gate still runs, but Stage 2 (agent triage) is skipped and verdict-dependent
   findings (CVEs, copyleft under a distributed ecosystem) downgrade to REVIEW; deterministic
   FAILs (e.g. AGPL) still block. (CLI equivalent: `gh secret set CURSOR_API_KEY`.)

2. **Make a FAIL block merges (optional — the gate is advisory by default).** A policy FAIL
   exits non-zero (a red X) but does not block merge until it's a required check. GitHub →
   **Settings → Branches → Add branch protection rule** for `main` → enable **Require status
   checks to pass before merging** → search for and select **`Dependency compliance gate
   (advisory)`** (the job's `name:`). Once required, PRs that touch the watched paths cannot
   merge while the gate FAILs. The check must have run at least once for GitHub to list it.

## Documentation

- **[AGENTS.md](AGENTS.md)** — full local development, testing, architecture, and project conventions
- **[docs/SKILLS-WORKFLOW.md](docs/SKILLS-WORKFLOW.md)** — SDLC skill workflow (human reference)

Internal demo app — no production deployment configured.
