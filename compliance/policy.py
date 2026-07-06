"""Policy engine: reconcile findings + agent verdicts against ``policy.yaml``.

``decide`` applies fixed precedence (ignore -> fail -> review -> default),
per-ecosystem ``distribution_model`` licence logic, SPDX-expression handling,
CVSS->severity mapping, and the confidence floor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from compliance.agent import AgentVerdict
from compliance.models import Finding, Outcome

_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}

# Restrictiveness order used to resolve SPDX expressions.
_FAMILY_RANK = {
    "allowed": 0,
    "review": 1,
    "unknown": 1,
    "reciprocal": 2,
    "network_copyleft": 3,
}

_SPDX_SPLIT = re.compile(r"\s+(?:OR|AND|WITH)\s+", re.IGNORECASE)


@dataclass
class Policy:
    """Parsed ``policy.yaml``."""

    policy_version: str
    last_reviewed: str
    distribution_model: dict[str, str]
    allowed: set[str]
    review: set[str]
    network_copyleft: set[str]
    reciprocal: set[str]
    unknown_action: str
    severity_thresholds: dict[str, float]
    ignore_when: list[dict]
    fail_when: list[dict]
    review_when: list[dict]
    default_action: str
    confidence_floor: str


def load_policy(path: str | Path) -> Policy:
    data = yaml.safe_load(Path(path).read_text())
    licenses = data.get("licenses", {})
    restricted = licenses.get("restricted", {})
    cve = data.get("cve", {})
    return Policy(
        policy_version=str(data["policy_version"]),
        last_reviewed=str(data["last_reviewed"]),
        distribution_model=dict(data["distribution_model"]),
        allowed=set(licenses.get("allowed", [])),
        review=set(licenses.get("review", [])),
        network_copyleft=set(restricted.get("network_copyleft", [])),
        reciprocal=set(restricted.get("reciprocal", [])),
        unknown_action=licenses.get("unknown_action", "review"),
        severity_thresholds=dict(cve.get("severity_thresholds", {})),
        ignore_when=list(cve.get("ignore_when", [])),
        fail_when=list(cve.get("fail_when", [])),
        review_when=list(cve.get("review_when", [])),
        default_action=cve.get("default_action", "review"),
        confidence_floor=data.get("confidence_floor", "medium"),
    )


def decide(finding: Finding, verdict: Optional[AgentVerdict], policy: Policy) -> Outcome:
    if finding.kind == "licence":
        return _decide_licence(finding, verdict, policy)
    return _decide_cve(finding, verdict, policy)


def licence_family(expression: str, policy: Policy) -> str:
    """Classify an SPDX licence expression into a policy family.

    Returns one of ``allowed``, ``review``, ``reciprocal``, ``network_copyleft``,
    or ``unknown``. Public wrapper over the internal classifier so callers (e.g.
    the reporter) can explain *why* a deterministic licence outcome was reached.
    """

    return _classify_licence(expression, policy)


# --- licences ----------------------------------------------------------------


def _decide_licence(finding: Finding, verdict: Optional[AgentVerdict], policy: Policy) -> Outcome:
    family = _classify_licence(finding.license or "", policy)
    if family == "allowed":
        return Outcome.PASS
    if family == "network_copyleft":
        return Outcome.FAIL
    if family == "review":
        return Outcome.REVIEW
    if family == "unknown":
        return _action_outcome(policy.unknown_action)

    # Reciprocal (GPL/LGPL): dormant under saas, agent-gated when distributed.
    model = policy.distribution_model.get(finding.ecosystem, "distributed")
    if model == "saas":
        return Outcome.PASS
    if verdict is None or verdict.obligation_triggers is None:
        return Outcome.REVIEW
    if not verdict.obligation_triggers:
        return Outcome.PASS
    if _below_floor(verdict.confidence, policy.confidence_floor):
        return Outcome.REVIEW
    return Outcome.FAIL


def _classify_licence(expression: str, policy: Policy) -> str:
    expression = expression.replace("(", " ").replace(")", " ").strip()
    if not expression:
        return "unknown"
    tokens = [t for t in _SPDX_SPLIT.split(expression) if t.strip()]
    families = [_classify_token(t, policy) for t in tokens]
    if len(families) == 1:
        return families[0]
    # OR -> most permissive (min rank); AND/WITH -> most restrictive (max rank).
    if re.search(r"\bOR\b", expression, re.IGNORECASE) and not re.search(
        r"\b(?:AND|WITH)\b", expression, re.IGNORECASE
    ):
        return min(families, key=lambda f: _FAMILY_RANK[f])
    return max(families, key=lambda f: _FAMILY_RANK[f])


def _classify_token(token: str, policy: Policy) -> str:
    token = token.strip()
    if _member(token, policy.allowed):
        return "allowed"
    if _member(token, policy.review):
        return "review"
    if _member(token, policy.network_copyleft):
        return "network_copyleft"
    if _member(token, policy.reciprocal):
        return "reciprocal"
    return "unknown"


def _member(token: str, names: set[str]) -> bool:
    upper = token.upper()
    return any(upper == name.upper() for name in names)


# --- CVEs --------------------------------------------------------------------


def _decide_cve(finding: Finding, verdict: Optional[AgentVerdict], policy: Policy) -> Outcome:
    severity = _severity_bucket(finding, policy)
    reachability = verdict.reachability if verdict and verdict.reachability else "unclear"
    scope = verdict.scope if verdict and verdict.scope else "prod"

    if _matches(policy.ignore_when, severity, reachability, scope):
        return Outcome.PASS
    if _matches(policy.fail_when, severity, reachability, scope):
        if verdict and _below_floor(verdict.confidence, policy.confidence_floor):
            return Outcome.REVIEW
        return Outcome.FAIL
    if _matches(policy.review_when, severity, reachability, scope):
        return Outcome.REVIEW
    return _action_outcome(policy.default_action)


def _severity_bucket(finding: Finding, policy: Policy) -> str:
    if finding.severity:
        return finding.severity
    if finding.cvss is not None:
        ranked = sorted(policy.severity_thresholds.items(), key=lambda kv: kv[1], reverse=True)
        for bucket, threshold in ranked:
            if finding.cvss >= threshold:
                return bucket
    return "UNKNOWN"


def _matches(rules: list[dict], severity: str, reachability: str, scope: str) -> bool:
    for rule in rules:
        if "severity" in rule and severity not in rule["severity"]:
            continue
        if "reachability" in rule and reachability not in rule["reachability"]:
            continue
        if "scope" in rule and scope not in rule["scope"]:
            continue
        return True
    return False


# --- shared ------------------------------------------------------------------


def _below_floor(confidence: str, floor: str) -> bool:
    return _CONFIDENCE_RANK.get(confidence, 0) < _CONFIDENCE_RANK.get(floor, 1)


def _action_outcome(action: str) -> Outcome:
    return {
        "pass": Outcome.PASS,
        "review": Outcome.REVIEW,
        "fail": Outcome.FAIL,
    }.get(action, Outcome.REVIEW)
