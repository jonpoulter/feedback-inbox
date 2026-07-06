import json
import sys
from pathlib import Path

import pytest

from compliance.models import Finding, Outcome
from compliance.policy import decide, load_policy
from compliance.scanner import _ensure_python_lock, parse_scanner_output, pre_filter

FIXTURES = Path(__file__).resolve().parent / "fixtures"
POLICY_PATH = Path(__file__).resolve().parent.parent / "compliance" / "policy.yaml"


@pytest.fixture()
def policy():
    return load_policy(POLICY_PATH)


@pytest.fixture()
def python_findings():
    raw = json.loads((FIXTURES / "osv_python.json").read_text())
    return parse_scanner_output(raw)


@pytest.fixture()
def npm_findings():
    raw = json.loads((FIXTURES / "osv_npm.json").read_text())
    return parse_scanner_output(raw)


def _by_package(findings, package, kind):
    return [f for f in findings if f.package == package and f.kind == kind]


def _one(findings, package, kind) -> Finding:
    matches = _by_package(findings, package, kind)
    assert len(matches) == 1, f"expected one {kind} finding for {package}, got {len(matches)}"
    return matches[0]


# --- parse_scanner_output: ecosystem + licences ------------------------------


def test_parse_maps_pypi_ecosystem_to_python(python_findings):
    assert python_findings, "expected findings from the python fixture"
    assert {f.ecosystem for f in python_findings} == {"python"}


def test_parse_maps_npm_ecosystem(npm_findings):
    assert {f.ecosystem for f in npm_findings} == {"npm"}


def test_parse_emits_one_licence_finding_per_package(python_findings):
    borb = _one(python_findings, "borb", "licence")
    assert borb.license == "AGPL-3.0-or-later"
    assert borb.version == "3.0.8"
    stem = _one(python_findings, "stem", "licence")
    assert stem.license == "LGPL-3.0"


def test_parse_normalises_deprecated_spdx_plus(npm_findings):
    # osv reports openpgp as ``LGPL-3.0+`` (deprecated); normalise to -or-later
    openpgp = _one(npm_findings, "openpgp", "licence")
    assert openpgp.license == "LGPL-3.0-or-later"


def test_parse_omits_absent_root_project(python_findings):
    # ``pip lock -e .`` does not lock the project itself, so no self finding.
    assert not _by_package(python_findings, "feedback-inbox", "licence")


# --- parse_scanner_output: CVEs ----------------------------------------------


def test_parse_emits_one_cve_finding_per_vuln_group(python_findings):
    cves = _by_package(python_findings, "starlette", "cve")
    assert len(cves) == 7
    assert all(c.ecosystem == "python" and c.version == "0.47.1" for c in cves)


def test_parse_prefers_cve_alias_as_finding_id(python_findings):
    ids = {c.id for c in _by_package(python_findings, "starlette", "cve")}
    # Every id should be the human-facing CVE alias, not the PYSEC/GHSA primary id.
    assert all(i.startswith("CVE-") for i in ids)
    assert "CVE-2026-48710" in ids


def test_parse_sets_cvss_from_group_max_severity(python_findings):
    # CVE-2025-62727 group has max_severity 7.5; severity bucketing is left to policy.
    cves = _by_package(python_findings, "starlette", "cve")
    cve = next(c for c in cves if c.id == "CVE-2025-62727")
    assert cve.cvss == pytest.approx(7.5)
    assert cve.severity is None


def test_npm_fixture_has_no_cve_findings(npm_findings):
    assert not [f for f in npm_findings if f.kind == "cve"]


# --- pre_filter: routing -----------------------------------------------------


def test_pre_filter_partitions_all_findings(python_findings, policy):
    pre_decided, needs_agent = pre_filter(python_findings, policy)
    assert len(pre_decided) + len(needs_agent) == len(python_findings)
    pre_ids = {id(f) for f, _ in pre_decided}
    agent_ids = {id(f) for f in needs_agent}
    assert pre_ids.isdisjoint(agent_ids)


def test_pre_decided_outcomes_match_decide_without_verdict(python_findings, policy):
    pre_decided, _ = pre_filter(python_findings, policy)
    for finding, outcome in pre_decided:
        assert outcome is decide(finding, None, policy)


def test_pre_filter_allowed_licence_is_pre_passed(python_findings, policy):
    pre_decided, needs_agent = pre_filter(python_findings, policy)
    fastapi = _one(python_findings, "fastapi", "licence")
    assert (fastapi, Outcome.PASS) in pre_decided
    assert fastapi not in needs_agent


def test_pre_filter_network_copyleft_is_pre_failed(python_findings, policy):
    pre_decided, _ = pre_filter(python_findings, policy)
    borb = _one(python_findings, "borb", "licence")
    assert (borb, Outcome.FAIL) in pre_decided


def test_pre_filter_reciprocal_under_saas_is_dormant_pass(python_findings, policy):
    # stem is LGPL-3.0; python ships as saas -> dormant, no agent needed.
    pre_decided, needs_agent = pre_filter(python_findings, policy)
    stem = _one(python_findings, "stem", "licence")
    assert (stem, Outcome.PASS) in pre_decided
    assert stem not in needs_agent


def test_pre_filter_reciprocal_under_distributed_needs_agent(npm_findings, policy):
    # openpgp is LGPL under npm (distributed) -> obligation is agent-assessed.
    _, needs_agent = pre_filter(npm_findings, policy)
    openpgp = _one(npm_findings, "openpgp", "licence")
    assert openpgp in needs_agent


def test_pre_filter_routes_all_cves_to_agent(python_findings, policy):
    _, needs_agent = pre_filter(python_findings, policy)
    cves = _by_package(python_findings, "starlette", "cve")
    assert all(c in needs_agent for c in cves)
    assert not any(f.kind == "cve" for f, _ in pre_filter(python_findings, policy)[0])


# --- run_scanner: Python lock generation -------------------------------------


def test_python_lock_uses_current_interpreter(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\nversion = '0.1.0'\n")
    calls = []

    def fake_run(cmd, cwd, check):
        calls.append((cmd, cwd, check))

    monkeypatch.setattr("compliance.scanner.subprocess.run", fake_run)

    pylock = _ensure_python_lock(tmp_path)

    assert pylock == tmp_path / "pylock.toml"
    assert calls == [
        ([sys.executable, "-m", "pip", "lock", "-e", ".", "-o", str(pylock)], tmp_path, True)
    ]
