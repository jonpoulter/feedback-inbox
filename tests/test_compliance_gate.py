import json
from pathlib import Path

import pytest
from cursor_sdk import CursorAgentError

from compliance import gate
from compliance.agent import AgentRunError, AgentVerdict
from compliance.gate import (
    EXIT_AGENT_ERROR,
    EXIT_GATE_FAIL,
    EXIT_PASS,
    EXIT_STARTUP_ERROR,
    evaluate,
    render_json,
    render_markdown,
    render_report,
    run_gate,
)
from compliance.models import Finding, Outcome
from compliance.policy import load_policy

POLICY_PATH = Path(__file__).resolve().parent.parent / "compliance" / "policy.yaml"


@pytest.fixture()
def policy():
    return load_policy(POLICY_PATH)


# --- fixtures / doubles ------------------------------------------------------


def lic(package, license, ecosystem="python") -> Finding:
    return Finding(
        id=f"LIC-{package}", package=package, ecosystem=ecosystem, kind="licence", license=license
    )


def cve(package="starlette", cvss=7.5) -> Finding:
    return Finding(
        id="CVE-2025-62727", package=package, ecosystem="python", kind="cve", cvss=cvss
    )


class FakeAgent:
    """Records calls and returns a canned verdict keyed by finding id."""

    def __init__(self, verdicts: dict[str, AgentVerdict]):
        self.verdicts = verdicts
        self.calls: list[str] = []

    def __call__(self, finding, cwd, api_key, **kw):
        self.calls.append(finding.id)
        return self.verdicts[finding.id]


def _outcome(report, finding_id):
    return next(r.outcome for r in report.results if r.finding.id == finding_id)


# --- evaluate: aggregation ---------------------------------------------------


def test_pre_decided_licences_resolve_without_agent(policy):
    findings = [
        lic("fastapi", "MIT"),
        lic("borb", "AGPL-3.0-or-later"),
        lic("stem", "LGPL-3.0"),
    ]
    agent = FakeAgent({})
    report = evaluate(findings, policy, cwd=".", api_key="k", agent_runner=agent)
    assert agent.calls == []  # nothing needed the agent
    assert _outcome(report, "LIC-fastapi") is Outcome.PASS
    assert _outcome(report, "LIC-borb") is Outcome.FAIL
    assert _outcome(report, "LIC-stem") is Outcome.PASS


def test_cve_reachable_high_fails(policy):
    agent = FakeAgent(
        {"CVE-2025-62727": AgentVerdict(reachability="reachable", scope="prod", confidence="high")}
    )
    report = evaluate([cve()], policy, cwd=".", api_key="k", agent_runner=agent)
    assert agent.calls == ["CVE-2025-62727"]
    assert _outcome(report, "CVE-2025-62727") is Outcome.FAIL


def test_cve_not_reachable_passes(policy):
    verdict = AgentVerdict(reachability="not_reachable", scope="prod", confidence="high")
    agent = FakeAgent({"CVE-2025-62727": verdict})
    report = evaluate([cve()], policy, cwd=".", api_key="k", agent_runner=agent)
    assert _outcome(report, "CVE-2025-62727") is Outcome.PASS


def test_reciprocal_distributed_triggers_fail(policy):
    finding = lic("openpgp", "LGPL-3.0-or-later", ecosystem="npm")
    agent = FakeAgent({"LIC-openpgp": AgentVerdict(obligation_triggers=True, confidence="high")})
    report = evaluate([finding], policy, cwd=".", api_key="k", agent_runner=agent)
    assert agent.calls == ["LIC-openpgp"]
    assert _outcome(report, "LIC-openpgp") is Outcome.FAIL


# --- Stage 2 skip when no API key -------------------------------------------


def test_stage2_skipped_without_api_key_downgrades_to_review(policy):
    findings = [cve(), lic("openpgp", "LGPL-3.0-or-later", ecosystem="npm")]
    agent = FakeAgent({})  # must never be called
    report = evaluate(findings, policy, cwd=".", api_key=None, agent_runner=agent)
    assert agent.calls == []
    assert report.stage2_skipped is True
    # decide(finding, None, policy): HIGH-CVSS CVE -> unclear -> REVIEW; reciprocal npm -> REVIEW
    assert _outcome(report, "CVE-2025-62727") is Outcome.REVIEW
    assert _outcome(report, "LIC-openpgp") is Outcome.REVIEW
    assert report.exit_code == EXIT_PASS  # REVIEW does not fail the gate


# --- exit codes --------------------------------------------------------------


def test_exit_pass_when_no_fail(policy):
    report = evaluate(
        [lic("fastapi", "MIT")], policy, cwd=".", api_key="k", agent_runner=FakeAgent({})
    )
    assert report.exit_code == EXIT_PASS


def test_exit_fail_when_any_finding_fails(policy):
    report = evaluate(
        [lic("borb", "AGPL-3.0-or-later")], policy, cwd=".", api_key="k", agent_runner=FakeAgent({})
    )
    assert report.exit_code == EXIT_GATE_FAIL


def test_run_gate_maps_cursor_agent_error_to_exit_1(policy, monkeypatch):
    def boom(*a, **k):
        raise CursorAgentError("no auth")

    monkeypatch.setattr(gate, "run_scanner", lambda target, pol: [cve()])
    code = run_gate(".", POLICY_PATH, api_key="k", agent_runner=boom)
    assert code == EXIT_STARTUP_ERROR


def test_run_gate_maps_agent_run_error_to_exit_2(policy, monkeypatch):
    def boom(*a, **k):
        raise AgentRunError("run failed")

    monkeypatch.setattr(gate, "run_scanner", lambda target, pol: [cve()])
    code = run_gate(".", POLICY_PATH, api_key="k", agent_runner=boom)
    assert code == EXIT_AGENT_ERROR


# --- report rendering --------------------------------------------------------


def test_report_includes_policy_metadata_and_mitigation(policy):
    agent = FakeAgent(
        {
            "CVE-2025-62727": AgentVerdict(
                reachability="reachable",
                scope="prod",
                confidence="high",
                rationale="host header path is live",
                mitigation="upgrade starlette>=1.0.1",
            )
        }
    )
    report = evaluate([cve()], policy, cwd=".", api_key="k", agent_runner=agent)
    text = render_report(report)
    assert policy.policy_version in text
    assert policy.last_reviewed in text
    assert "upgrade starlette>=1.0.1" in text
    assert "FAIL" in text


# --- run_gate returns int + wires scanner/agent ------------------------------


def test_evaluate_emits_progress_lines(policy):
    verdict = AgentVerdict(reachability="not_reachable", scope="prod", confidence="high")
    agent = FakeAgent({"CVE-2025-62727": verdict})
    lines: list[str] = []
    evaluate(
        [lic("fastapi", "MIT"), cve()],
        policy,
        cwd=".",
        api_key="k",
        agent_runner=agent,
        progress=lines.append,
    )
    joined = "\n".join(lines)
    assert "1 finding(s) pre-decided, 1 need agent triage" in joined
    # per-finding line shows position, package/id, and the resolved outcome
    assert "Stage 2 [1/1] starlette CVE-2025-62727 → PASS" in joined


def test_evaluate_progress_notes_stage2_skip_without_key(policy):
    lines: list[str] = []
    evaluate(
        [cve()], policy, cwd=".", api_key=None, agent_runner=FakeAgent({}), progress=lines.append
    )
    assert any("skipping Stage 2" in line for line in lines)


def test_run_gate_returns_exit_code(monkeypatch):
    monkeypatch.setattr(gate, "run_scanner", lambda target, pol: [lic("borb", "AGPL-3.0-or-later")])
    code = run_gate(".", POLICY_PATH, api_key=None, agent_runner=FakeAgent({}))
    assert code == EXIT_GATE_FAIL


def test_main_reads_api_key_from_env_and_returns_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("CURSOR_API_KEY", "k")
    monkeypatch.setattr(gate, "run_scanner", lambda target, pol: [lic("borb", "AGPL-3.0-or-later")])
    monkeypatch.setattr(gate, "run_cursor_agent", FakeAgent({}))
    code = gate.main([".", "--policy", str(POLICY_PATH)])
    out = capsys.readouterr().out
    assert code == EXIT_GATE_FAIL
    assert "FAIL" in out


# --- markdown / json renderers ----------------------------------------------


def _cve(id, cvss):
    return Finding(id=id, package="starlette", ecosystem="python", kind="cve", cvss=cvss)


def _mixed_report(policy):
    findings = [
        lic("fastapi", "MIT"),  # permissive PASS -> collapsible
        lic("borb", "AGPL-3.0-or-later"),  # deterministic FAIL
        lic("stem", "LGPL-3.0"),  # reciprocal, dormant PASS (saas)
        lic("certifi", "MPL-2.0"),  # reciprocal, dormant PASS (saas)
        _cve("CVE-2025-62727", 7.5),  # agent CVE -> not reachable PASS
        _cve("CVE-2026-48710", 6.5),  # agent CVE -> reachable REVIEW + mitigation
        lic("openpgp", "LGPL-3.0-or-later", ecosystem="npm"),  # agent licence
    ]
    verdicts = {
        "CVE-2025-62727": AgentVerdict(
            reachability="not_reachable", scope="prod", confidence="high", rationale="unused path"
        ),
        "CVE-2026-48710": AgentVerdict(
            reachability="reachable",
            scope="prod",
            confidence="high",
            rationale="host header path is live",
            mitigation="upgrade starlette>=1.3.0",
        ),
        "LIC-openpgp": AgentVerdict(
            obligation_triggers=False, confidence="high", rationale="tree-shaken out"
        ),
    }
    return evaluate(findings, policy, cwd=".", api_key="k", agent_runner=FakeAgent(verdicts))


def test_render_markdown_separates_agent_and_deterministic(policy):
    md = render_markdown(_mixed_report(policy))
    assert "## Agent-gated findings" in md
    assert "### CVEs" in md
    assert "### Licences" in md
    assert "## Deterministic findings" in md
    # Agent CVE: reachable REVIEW carries its mitigation.
    assert "CVE-2026-48710" in md
    assert "upgrade starlette>=1.3.0" in md
    # Deterministic explanations for the non-permissive licences.
    assert "borb" in md and "network-copyleft" in md
    assert "stem" in md and "certifi" in md
    assert "dormant under saas" in md


def test_render_markdown_collapses_permissive_pass(policy):
    md = render_markdown(_mixed_report(policy))
    # The lone MIT dependency is folded into the one-line summary, not its own row.
    assert "Permissive / allowlisted licences:** 1 dependencies" in md
    assert "MIT" in md
    assert "fastapi" not in md


def test_render_json_flags_decision_path_and_verdict(policy):
    data = json.loads(render_json(_mixed_report(policy)))
    assert data["gate_result"] == "FAIL"
    assert data["counts"]["FAIL"] == 1
    by_key = {
        (f["kind"], f.get("cve") or f.get("license"), f["package"]): f for f in data["findings"]
    }

    borb = by_key[("licence", "AGPL-3.0-or-later", "borb")]
    assert borb["decision_path"] == "deterministic"
    assert "network-copyleft" in borb["reason"]
    assert "verdict" not in borb

    reachable = by_key[("cve", "CVE-2026-48710", "starlette")]
    assert reachable["decision_path"] == "agent"
    assert reachable["verdict"]["reachability"] == "reachable"
    assert reachable["verdict"]["mitigation"] == "upgrade starlette>=1.3.0"

    # JSON keeps the full list (no collapsing), including the permissive MIT dep.
    assert ("licence", "MIT", "fastapi") in by_key
    assert all(f["decision_path"] in {"agent", "deterministic"} for f in data["findings"])


def test_cli_format_json_emits_valid_json(monkeypatch, capsys):
    monkeypatch.setenv("CURSOR_API_KEY", "")
    monkeypatch.setattr(gate, "run_scanner", lambda target, pol: [lic("fastapi", "MIT")])
    code = gate.main([".", "--policy", str(POLICY_PATH), "--format", "json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == EXIT_PASS
    assert payload["gate_result"] == "PASS"
    assert payload["findings"][0]["package"] == "fastapi"
