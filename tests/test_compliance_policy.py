from pathlib import Path

import pytest

from compliance.agent import AgentVerdict
from compliance.models import Finding, Outcome
from compliance.policy import decide, load_policy

POLICY_PATH = Path(__file__).resolve().parent.parent / "compliance" / "policy.yaml"


@pytest.fixture()
def policy():
    return load_policy(POLICY_PATH)


def licence(license: str, ecosystem: str = "python") -> Finding:
    return Finding(
        id=f"LIC-{license}",
        package="demo",
        ecosystem=ecosystem,
        kind="licence",
        license=license,
    )


def cve(severity=None, cvss=None) -> Finding:
    return Finding(
        id="CVE-DEMO",
        package="demo",
        ecosystem="python",
        kind="cve",
        severity=severity,
        cvss=cvss,
    )


# --- load_policy -------------------------------------------------------------


def test_load_policy_reads_metadata_and_models(policy):
    assert policy.policy_version == "1.1.0"
    assert policy.last_reviewed == "2026-07-03"
    assert policy.distribution_model == {"python": "saas", "npm": "distributed"}
    assert "MIT" in policy.allowed
    assert {"MIT-0", "CC0-1.0", "BlueOak-1.0.0", "PSF-2.0"} <= policy.allowed
    assert "AGPL-3.0" in policy.network_copyleft
    assert "GPL-3.0" in policy.reciprocal
    # Weak/file-level copyleft is now modelled as reciprocal (was a flat review).
    assert {"MPL-2.0", "EPL-2.0", "CDDL-1.0"} <= policy.reciprocal
    assert policy.review == set()


# --- licences ----------------------------------------------------------------


def test_allowed_license_passes(policy):
    assert decide(licence("MIT"), None, policy) is Outcome.PASS


def test_network_copyleft_fails_under_saas(policy):
    assert decide(licence("AGPL-3.0", "python"), None, policy) is Outcome.FAIL


def test_network_copyleft_fails_under_distributed(policy):
    assert decide(licence("AGPL-3.0", "npm"), None, policy) is Outcome.FAIL


def test_reciprocal_dormant_under_saas_passes(policy):
    assert decide(licence("GPL-3.0", "python"), None, policy) is Outcome.PASS


def test_reciprocal_distributed_fails_when_obligation_triggers(policy):
    verdict = AgentVerdict(obligation_triggers=True, confidence="high")
    assert decide(licence("GPL-3.0", "npm"), verdict, policy) is Outcome.FAIL


def test_reciprocal_distributed_passes_when_not_triggered(policy):
    verdict = AgentVerdict(obligation_triggers=False, confidence="high")
    assert decide(licence("GPL-3.0", "npm"), verdict, policy) is Outcome.PASS


def test_reciprocal_distributed_low_confidence_downgrades_to_review(policy):
    verdict = AgentVerdict(obligation_triggers=True, confidence="low")
    assert decide(licence("GPL-3.0", "npm"), verdict, policy) is Outcome.REVIEW


def test_newly_allowed_licenses_pass(policy):
    for name in ("MIT-0", "CC0-1.0", "BlueOak-1.0.0", "PSF-2.0"):
        assert decide(licence(name), None, policy) is Outcome.PASS


def test_mpl_dormant_under_saas_passes(policy):
    # MPL/EPL/CDDL are reciprocal now: file-level copyleft is dormant when hosted.
    assert decide(licence("MPL-2.0", "python"), None, policy) is Outcome.PASS


def test_mpl_distributed_without_verdict_reviews(policy):
    # Under a distributed ecosystem it is agent-gated; absent a verdict -> REVIEW.
    assert decide(licence("MPL-2.0", "npm"), None, policy) is Outcome.REVIEW


def test_unknown_license_uses_unknown_action_review(policy):
    assert decide(licence("Weird-Custom-1.0", "python"), None, policy) is Outcome.REVIEW


def test_spdx_or_picks_most_permissive(policy):
    # MIT OR GPL-3.0 is satisfiable via MIT -> allowed -> PASS even on npm.
    assert decide(licence("MIT OR GPL-3.0", "npm"), None, policy) is Outcome.PASS


def test_spdx_and_picks_most_restrictive(policy):
    # MIT AND GPL-3.0 -> GPL dominates; on npm it is agent-gated.
    verdict = AgentVerdict(obligation_triggers=True, confidence="high")
    assert decide(licence("MIT AND GPL-3.0", "npm"), verdict, policy) is Outcome.FAIL


def test_spdx_with_exception_classifies_as_reciprocal(policy):
    # GPL-2.0-only WITH Classpath-exception-2.0 -> reciprocal; dormant under saas.
    assert (
        decide(licence("GPL-2.0-only WITH Classpath-exception-2.0", "python"), None, policy)
        is Outcome.PASS
    )


# --- CVEs --------------------------------------------------------------------


def test_cve_critical_reachable_fails(policy):
    verdict = AgentVerdict(reachability="reachable", scope="prod", confidence="high")
    assert decide(cve(severity="CRITICAL"), verdict, policy) is Outcome.FAIL


def test_cve_fail_low_confidence_downgrades_to_review(policy):
    verdict = AgentVerdict(reachability="reachable", scope="prod", confidence="low")
    assert decide(cve(severity="CRITICAL"), verdict, policy) is Outcome.REVIEW


def test_cve_not_reachable_is_ignored_and_passes(policy):
    verdict = AgentVerdict(reachability="not_reachable", scope="prod", confidence="high")
    assert decide(cve(severity="CRITICAL"), verdict, policy) is Outcome.PASS


def test_cve_dev_scope_ignored_before_fail(policy):
    # Precedence: ignore_when (dev scope) beats fail_when even for a reachable CRITICAL.
    verdict = AgentVerdict(reachability="reachable", scope="dev", confidence="high")
    assert decide(cve(severity="CRITICAL"), verdict, policy) is Outcome.PASS


def test_cve_critical_unclear_reviews(policy):
    verdict = AgentVerdict(reachability="unclear", scope="prod", confidence="high")
    assert decide(cve(severity="CRITICAL"), verdict, policy) is Outcome.REVIEW


def test_cve_medium_reachable_reviews(policy):
    verdict = AgentVerdict(reachability="reachable", scope="prod", confidence="high")
    assert decide(cve(severity="MEDIUM"), verdict, policy) is Outcome.REVIEW


def test_cve_unknown_severity_reviews(policy):
    verdict = AgentVerdict(reachability="reachable", scope="prod", confidence="high")
    assert decide(cve(severity="UNKNOWN"), verdict, policy) is Outcome.REVIEW


def test_cve_severity_derived_from_cvss(policy):
    verdict = AgentVerdict(reachability="reachable", scope="prod", confidence="high")
    assert decide(cve(cvss=9.5), verdict, policy) is Outcome.FAIL


# --- mitigation (advisory field for reachable CVEs) --------------------------


def test_agent_verdict_carries_mitigation():
    verdict = AgentVerdict(
        reachability="reachable",
        scope="prod",
        confidence="high",
        mitigation="Upgrade starlette>=1.0.1; add TrustedHostMiddleware.",
    )
    assert verdict.mitigation == "Upgrade starlette>=1.0.1; add TrustedHostMiddleware."


def test_mitigation_is_advisory_and_does_not_change_verdict(policy):
    verdict = AgentVerdict(
        reachability="reachable", scope="prod", confidence="high", mitigation="patch"
    )
    assert decide(cve(severity="CRITICAL"), verdict, policy) is Outcome.FAIL


def test_agent_verdict_mitigation_defaults_to_none():
    assert AgentVerdict(reachability="not_reachable").mitigation is None
