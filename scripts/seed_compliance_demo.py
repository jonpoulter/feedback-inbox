#!/usr/bin/env python3
"""Seed (and ``--undo``) demo compliance findings into the real manifests.

Mirrors ``scripts/reseed_demo_bug.py``: idempotent, intent-based text edits that
are exactly reversible, so ``seed`` then ``--undo`` leaves ``git status`` clean.

Injects install-safe dependencies that exercise every gate verdict path:

  Python (``pyproject.toml`` -> ``pip lock`` -> ``pylock.toml``; ecosystem=saas)
    borb      (AGPL-3.0-or-later) -> network-copyleft hard FAIL, usage-independent
    stem      (LGPL-3.0)          -> reciprocal, dormant PASS under saas
    starlette (0.47.1, CVEs)      -> genuinely used (FastAPI's ASGI core) but the
                                     vulnerable multipart/Range paths are never hit
                                     in this JSON-only app -> agent downgrades to
                                     PASS/REVIEW; a reachable CVE yields a mitigation

  npm (``frontend/package.json`` -> ``package-lock.json``; ecosystem=distributed)
    openpgp (LGPL-3.0+) -> reciprocal, agent-gated under distributed

  The same LGPL family under two ecosystems (Python saas vs npm distributed) is the
  per-ecosystem ``distribution_model`` demonstration.

``pylock.toml`` is generated on demand by the gate (it is gitignored), so this
script only edits ``pyproject.toml`` on the Python side. The npm lockfile IS
committed, so it is regenerated in place with ``npm install --package-lock-only``.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
FRONTEND = ROOT / "frontend"
PACKAGE_JSON = FRONTEND / "package.json"

# --- Python (pyproject.toml) -------------------------------------------------
# Insert the demo deps immediately after the last real dependency so the reverse
# is a single exact substring removal.
PY_ANCHOR = '    "sentry-sdk[fastapi]>=2.0",\n'
PY_BLOCK = (
    '    "borb==3.0.8",  # compliance-demo: AGPL-3.0-or-later (network-copyleft FAIL)\n'
    '    "stem==1.8.2",  # compliance-demo: LGPL-3.0 (dormant PASS under saas)\n'
    '    "starlette==0.47.1",  # compliance-demo: CVEs in unused multipart/Range paths\n'
)

# --- npm (frontend/package.json) ---------------------------------------------
PKG_ANCHOR = '  "dependencies": {\n'
PKG_BLOCK = (
    '    "openpgp": "6.3.1",\n'
)


def _read(path: Path) -> str:
    return path.read_text()


def is_seeded() -> bool:
    return "compliance-demo" in _read(PYPROJECT) and '"openpgp"' in _read(PACKAGE_JSON)


def _seed_text(path: Path, anchor: str, block: str) -> bool:
    text = _read(path)
    if block in text:
        return False
    if anchor not in text:
        raise SystemExit(f"error: anchor not found in {path.name}; manifest changed?")
    path.write_text(text.replace(anchor, anchor + block, 1))
    return True


def _undo_text(path: Path, block: str) -> bool:
    text = _read(path)
    if block not in text:
        return False
    path.write_text(text.replace(block, "", 1))
    return True


def regen_npm_lock() -> None:
    """Regenerate package-lock.json in place (deterministic from package.json)."""
    subprocess.run(
        ["npm", "install", "--package-lock-only", "--ignore-scripts"],
        cwd=FRONTEND,
        check=True,
    )


def seed() -> None:
    if is_seeded():
        print("Already seeded — demo compliance deps are present.")
        return
    _seed_text(PYPROJECT, PY_ANCHOR, PY_BLOCK)
    _seed_text(PACKAGE_JSON, PKG_ANCHOR, PKG_BLOCK)
    regen_npm_lock()
    print(
        "Seeded demo compliance deps:\n"
        "  pyproject.toml : borb==3.0.8 (AGPL), stem==1.8.2 (LGPL), starlette==0.47.1 (CVEs)\n"
        "  package.json   : openpgp@6.3.1 (LGPL)\n"
        "Run `pip lock -e . -o pylock.toml` (or the gate) to lock the Python side."
    )


def undo() -> None:
    changed = _undo_text(PYPROJECT, PY_BLOCK)
    changed = _undo_text(PACKAGE_JSON, PKG_BLOCK) or changed
    if not changed:
        print("Nothing to undo — demo compliance deps are not present.")
        return
    regen_npm_lock()
    print("Reverted demo compliance deps from pyproject.toml and frontend/package.json.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--undo",
        action="store_true",
        help="Remove the demo compliance dependencies and restore the manifests.",
    )
    args = parser.parse_args(argv)
    if args.undo:
        undo()
    else:
        seed()
    return 0


if __name__ == "__main__":
    sys.exit(main())
