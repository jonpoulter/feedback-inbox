import re
from pathlib import Path

import pytest


WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "compliance-gate.yml"


def _watched_path_pattern() -> re.Pattern[str]:
    text = WORKFLOW.read_text()
    match = re.search(r"grep -qE \\\s*\n\s*'([^']+)'", text)
    assert match is not None, "could not find compliance-gate watched-path regex"
    return re.compile(match.group(1))


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "frontend/package-lock.json",
        "compliance/agent.py",
        "app/main.py",
        "frontend/src/App.tsx",
    ],
)
def test_compliance_gate_runs_for_dependency_or_reachability_changes(path):
    assert _watched_path_pattern().search(path)


@pytest.mark.parametrize("path", ["README.md", "docs/features/example.md"])
def test_compliance_gate_still_skips_docs_only_changes(path):
    assert _watched_path_pattern().search(path) is None
