import re
from pathlib import Path


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "compliance-gate.yml"


def _watched_path_pattern() -> re.Pattern[str]:
    workflow = WORKFLOW.read_text()
    match = re.search(r"grep -qE \\\s*\n\s*'([^']+)'", workflow)
    assert match is not None, "workflow should define the watched-path grep expression"
    return re.compile(match.group(1))


def test_compliance_workflow_runs_for_root_cli_shim_changes():
    pattern = _watched_path_pattern()

    assert pattern.search("compliance_gate.py")


def test_compliance_workflow_runs_for_its_own_definition_changes():
    pattern = _watched_path_pattern()

    assert pattern.search(".github/workflows/compliance-gate.yml")
