#!/usr/bin/env python3
"""Re-seed the demo divide-by-zero bug after a Cloud Agent fix has merged.

Intent-based transform (not a git patch):

1. Remove the ``total`` guard in ``app/services.py`` so ``get_stats`` divides
   by zero on an empty filtered inbox again.
2. Remove exactly the tests the reintroduced bug breaks — discovered by
   *running the suite* and reading the failures, not by matching hard-coded
   test names. This keeps the reseed working when successive agent PRs name
   their regression tests differently.
3. Drop any imports left unused by those removals.

Does not add crash tests; the bug is verified at runtime (curl / UI), not in
pytest. The reseed leaves the suite green ("broken but green main").
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVICES = ROOT / "app" / "services.py"

# Test files the reseed is allowed to edit. A failure outside these is a signal
# that something unexpected changed, so the reseed aborts rather than guess.
MANAGED_TEST_FILES = {
    "tests/test_api.py": ROOT / "tests" / "test_api.py",
    "tests/test_services.py": ROOT / "tests" / "test_services.py",
}

GUARDED = "percent_reviewed = round(reviewed / total * 100) if total else 0"
UNGUARDED = "percent_reviewed = round(reviewed / total * 100)"

# Safety bound on the discover-and-remove loop (removals never add failures,
# so one pass is expected; extra passes only guard against surprises).
MAX_PASSES = 5


def _tool_cmd(tool: str) -> list[str]:
    venv_tool = ROOT / ".venv" / "bin" / tool
    if venv_tool.exists():
        return [str(venv_tool)]
    return [sys.executable, "-m", tool]


def failing_tests() -> list[tuple[str, str]]:
    """Return ``(relative_file, function_name)`` for each failing/erroring test."""
    proc = subprocess.run(
        [*_tool_cmd("pytest"), "-q", "--tb=no", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    failures: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in proc.stdout.splitlines():
        if not (line.startswith("FAILED ") or line.startswith("ERROR ")):
            continue
        node = line.split(" ", 1)[1].split(" ", 1)[0]
        if "::" not in node:
            raise SystemExit(
                f"error: reseed cannot map pytest failure to a test function: {line.strip()}"
            )
        file_part, _, test_part = node.partition("::")
        func = test_part.split("[", 1)[0].split("::")[-1]
        key = (file_part, func)
        if key not in seen:
            seen.add(key)
            failures.append(key)
    if not failures and proc.returncode != 0:
        raise SystemExit(
            "error: pytest failed but no FAILED/ERROR lines were parsed:\n" + proc.stdout
        )
    return failures


def remove_test_function(text: str, func_name: str) -> str:
    marker = f"def {func_name}"
    if marker not in text:
        return text
    start = text.index(marker)
    rest = text[start + 1 :]
    next_def = rest.find("\ndef ")
    end = start + 1 + next_def if next_def != -1 else len(text)
    return text[:start].rstrip() + "\n\n" + text[end:].lstrip()


def reseed_services() -> bool:
    text = SERVICES.read_text()
    if UNGUARDED in text and GUARDED not in text:
        return False
    if GUARDED not in text:
        raise SystemExit(
            "error: expected guarded get_stats line in app/services.py — "
            "is main already reseeded or was get_stats changed?"
        )
    SERVICES.write_text(text.replace(GUARDED, UNGUARDED, 1))
    return True


def prune_unused_imports() -> None:
    """Drop imports left unused after test removals (ruff F401)."""
    try:
        subprocess.run(
            [
                *_tool_cmd("ruff"),
                "check",
                "--fix-only",
                "--select",
                "F401",
                *(str(p) for p in MANAGED_TEST_FILES.values()),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        # ruff unavailable: skip; the wrapper's ruff step still flags leftovers.
        pass


def remove_bug_breaking_tests(failures: list[tuple[str, str]]) -> int:
    """Remove tests broken by the reintroduced bug. Returns the count removed."""
    removed = 0
    for _ in range(MAX_PASSES):
        if not failures:
            break
        progressed = False
        for rel, func in failures:
            path = MANAGED_TEST_FILES.get(rel)
            if path is None:
                raise SystemExit(
                    f"error: reintroduced bug breaks unmanaged test {rel}::{func}; "
                    "reseed only removes tests in " + ", ".join(MANAGED_TEST_FILES)
                )
            text = path.read_text()
            new_text = remove_test_function(text, func)
            if new_text != text:
                path.write_text(new_text)
                removed += 1
                progressed = True
        if not progressed:
            raise SystemExit(
                "error: could not remove failing test(s): "
                + ", ".join(f"{r}::{f}" for r, f in failures)
            )
        prune_unused_imports()
        failures = failing_tests()
    else:
        if failing_tests():
            raise SystemExit("error: suite still failing after reseed; aborting")
    return removed


def main() -> None:
    services_changed = reseed_services()
    failures = failing_tests()
    if not failures:
        if services_changed:
            print("Demo bug reseeded (services only; no contradicting tests found).")
        else:
            print("Already reseeded — demo bug is present.")
        return
    removed = remove_bug_breaking_tests(failures)
    print(f"Demo bug reseeded (services + {removed} test(s) removed).")


if __name__ == "__main__":
    main()
