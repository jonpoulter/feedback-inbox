"""Stage 1: deterministic dependency scanning via osv-scanner.

``run_scanner`` generates the ephemeral Python lock and shells osv-scanner once
per lockfile; ``parse_scanner_output`` normalises the (v1/v2-tolerant) JSON into
``Finding``s; ``pre_filter`` routes findings whose outcome is deterministic
without spending agent tokens, leaving only verdict-dependent findings for
Stage 2.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

from compliance.models import Ecosystem, Finding, Outcome
from compliance.policy import Policy, _classify_licence, decide

# osv-scanner ecosystem label -> our internal ecosystem key.
_ECOSYSTEM = {"PyPI": "python", "npm": "npm"}

# Deprecated SPDX "or later" shorthand (e.g. ``LGPL-3.0+``) -> canonical form.
_SPDX_PLUS = re.compile(r"\+(?=\s|$)")


# --- parsing -----------------------------------------------------------------


def parse_scanner_output(raw: dict) -> list[Finding]:
    """Normalise one osv-scanner JSON document into ``Finding``s.

    Emits one licence finding per package (SPDX ``+`` normalised) and one CVE
    finding per deduplicated vuln *group* (osv already merges aliased advisories),
    carrying the group's ``max_severity`` as CVSS. Severity bucketing is left to
    ``policy`` so thresholds have a single source of truth.
    """

    findings: list[Finding] = []
    for result in raw.get("results", []):
        for pkg in result.get("packages", []):
            meta = pkg.get("package", {})
            name = meta.get("name")
            if not name:
                continue
            ecosystem = _map_ecosystem(meta.get("ecosystem", ""))
            version = meta.get("version")

            licence = _licence_finding(pkg, name, version, ecosystem)
            if licence is not None:
                findings.append(licence)

            findings.extend(_cve_findings(pkg, name, version, ecosystem))
    return findings


def _map_ecosystem(label: str) -> Ecosystem:
    return _ECOSYSTEM.get(label, label.lower())  # type: ignore[return-value]


def _licence_finding(
    pkg: dict, name: str, version: Optional[str], ecosystem: Ecosystem
) -> Optional[Finding]:
    licenses = [str(x) for x in pkg.get("licenses", []) if str(x).strip()]
    if not licenses:
        return None
    # Multiple detected licences -> treat conjunctively (most restrictive wins).
    expression = " AND ".join(_normalise_spdx(x) for x in licenses)
    return Finding(
        id=f"LIC-{name}",
        package=name,
        ecosystem=ecosystem,
        kind="licence",
        version=version,
        license=expression,
    )


def _cve_findings(
    pkg: dict, name: str, version: Optional[str], ecosystem: Ecosystem
) -> list[Finding]:
    groups = pkg.get("groups")
    if groups:
        return [
            Finding(
                id=_group_id(group),
                package=name,
                ecosystem=ecosystem,
                kind="cve",
                version=version,
                cvss=_max_severity(group),
            )
            for group in groups
        ]
    # v1 fallback: no group dedup -> one finding per raw vulnerability.
    return [
        Finding(
            id=_prefer_cve(vuln.get("aliases", []), vuln.get("id", "")),
            package=name,
            ecosystem=ecosystem,
            kind="cve",
            version=version,
        )
        for vuln in pkg.get("vulnerabilities", [])
    ]


def _group_id(group: dict) -> str:
    return _prefer_cve(group.get("aliases", []), (group.get("ids") or [""])[0])


def _prefer_cve(aliases: list[str], fallback: str) -> str:
    for alias in aliases:
        if str(alias).startswith("CVE-"):
            return str(alias)
    return fallback


def _max_severity(group: dict) -> Optional[float]:
    raw = group.get("max_severity")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _normalise_spdx(expression: str) -> str:
    return _SPDX_PLUS.sub("-or-later", expression.strip())


# --- pre-filter --------------------------------------------------------------


def pre_filter(
    findings: list[Finding], policy: Policy
) -> tuple[list[tuple[Finding, Outcome]], list[Finding]]:
    """Split findings into deterministic outcomes vs. those needing the agent.

    A finding is routed to Stage 2 only when ``decide`` genuinely depends on the
    agent verdict:

    * every CVE (reachability/scope are unknown until the agent inspects usage);
    * reciprocal (GPL/LGPL) licences under a ``distributed`` ecosystem, where the
      obligation is agent-assessed.

    Everything else is decided now via ``decide(finding, None, policy)`` — allowed
    (PASS), network-copyleft (FAIL), reciprocal-under-saas (dormant PASS), and
    review/unknown licences (REVIEW, which no verdict can override). The
    pre-decided outcome therefore always equals the finding's final outcome.
    """

    pre_decided: list[tuple[Finding, Outcome]] = []
    needs_agent: list[Finding] = []
    for finding in findings:
        if _needs_agent(finding, policy):
            needs_agent.append(finding)
        else:
            pre_decided.append((finding, decide(finding, None, policy)))
    return pre_decided, needs_agent


def _needs_agent(finding: Finding, policy: Policy) -> bool:
    if finding.kind == "cve":
        return True
    family = _classify_licence(finding.license or "", policy)
    if family != "reciprocal":
        return False
    return policy.distribution_model.get(finding.ecosystem, "distributed") == "distributed"


# --- scanning ----------------------------------------------------------------


def run_scanner(target: str | Path, policy: Policy) -> list[Finding]:
    """Scan a project's Python and npm lockfiles and return normalised findings.

    Generates an ephemeral ``pylock.toml`` (osv-scanner cannot read
    ``pyproject.toml`` directly) and scans it plus ``frontend/package-lock.json``.
    osv-scanner's exit code is intentionally ignored: it exits non-zero whenever
    it finds anything, which is the normal case here.
    """

    root = Path(target)
    allowlist = ",".join(sorted(policy.allowed))
    findings: list[Finding] = []

    pylock = _ensure_python_lock(root)
    if pylock is not None:
        findings.extend(parse_scanner_output(_osv_scan(pylock, allowlist)))

    npm_lock = root / "frontend" / "package-lock.json"
    if npm_lock.exists():
        findings.extend(parse_scanner_output(_osv_scan(npm_lock, allowlist)))

    return findings


def _ensure_python_lock(root: Path) -> Optional[Path]:
    if not (root / "pyproject.toml").exists():
        return None
    pylock = root / "pylock.toml"
    subprocess.run(
        [sys.executable, "-m", "pip", "lock", "-e", ".", "-o", str(pylock)],
        cwd=root,
        check=True,
    )
    return pylock


def _osv_scan(lockfile: Path, allowlist: str) -> dict:
    proc = subprocess.run(
        [
            "osv-scanner",
            "scan",
            "source",
            "--format",
            "json",
            "--all-packages",
            f"--licenses={allowlist}",
            "--lockfile",
            str(lockfile),
        ],
        capture_output=True,
        text=True,
        check=False,  # osv-scanner exits 1 on any finding; parse regardless.
    )
    if not proc.stdout.strip():
        raise RuntimeError(f"osv-scanner produced no output for {lockfile}: {proc.stderr}")
    return json.loads(proc.stdout)
