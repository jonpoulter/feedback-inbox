"""Stage 3 orchestration and the ``compliance-gate`` CLI entry point.

Wires the pipeline together: scan (Stage 1) -> pre-filter -> agent fan-out
(Stage 2) -> reconcile against policy -> report and return an exit code.

Layering:

* ``evaluate`` — pure aggregation over already-collected findings. Takes an
  injected ``agent_runner`` so it is fully testable without a live SDK.
* ``run_gate`` — I/O layer: load policy, scan, evaluate, print the report, and
  map the SDK's two failure modes to exit codes.
* ``main`` — CLI: parse argv, read ``CURSOR_API_KEY`` from the environment.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from compliance.agent import AgentRunError, AgentVerdict, run_cursor_agent
from compliance.models import Finding, Outcome
from compliance.policy import Policy, decide, licence_family, load_policy
from compliance.scanner import pre_filter, run_scanner

EXIT_PASS = 0
EXIT_STARTUP_ERROR = 1  # thrown CursorAgentError: run never started
EXIT_AGENT_ERROR = 2  # AgentRunError (result.status == "error"): run started but failed
EXIT_GATE_FAIL = 3  # policy verdict is FAIL

AgentRunner = Callable[..., AgentVerdict]
Progress = Callable[[str], None]


def _noop(_message: str) -> None:
    pass


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


@dataclass
class FindingResult:
    """One finding's terminal outcome.

    ``verdict`` is set only when Stage 2 (the agent) assessed it — its presence is
    the "agent-gated vs deterministic" flag. Deterministic findings instead carry a
    ``reason`` (why policy decided as it did) and ``collapsible`` (permissive
    allowlisted PASS, folded into a one-line summary by the reporter).
    """

    finding: Finding
    outcome: Outcome
    verdict: Optional[AgentVerdict] = None
    reason: Optional[str] = None
    collapsible: bool = False

    @property
    def agent_gated(self) -> bool:
        return self.verdict is not None


@dataclass
class GateReport:
    results: list[FindingResult]
    policy_version: str
    last_reviewed: str
    stage2_skipped: bool = False
    agent_calls: int = 0
    counts: dict[Outcome, int] = field(default_factory=dict)

    @property
    def exit_code(self) -> int:
        return EXIT_GATE_FAIL if self.counts.get(Outcome.FAIL, 0) else EXIT_PASS


# --- pure aggregation --------------------------------------------------------


def evaluate(
    findings: list[Finding],
    policy: Policy,
    *,
    cwd: str | Path,
    api_key: Optional[str],
    agent_runner: AgentRunner,
    progress: Optional[Progress] = None,
) -> GateReport:
    """Reconcile findings against policy, calling the agent only where needed.

    ``pre_filter`` decides everything deterministic; the remainder is sent to
    ``agent_runner`` (one call per finding) when ``api_key`` is set. With no key,
    Stage 2 is skipped gracefully — those findings fall back to
    ``decide(finding, None, policy)``, which routes CVEs and reciprocal-distributed
    licences to REVIEW (a human), never a silent PASS.

    ``progress`` (optional) receives short human-readable lines as work proceeds;
    it defaults to a no-op so the function stays pure and quiet under test.
    """

    emit = progress or _noop
    pre_decided, needs_agent = pre_filter(findings, policy)
    results = [_deterministic_result(f, outcome, policy) for f, outcome in pre_decided]
    emit(
        f"[compliance-gate] {len(pre_decided)} finding(s) pre-decided, "
        f"{len(needs_agent)} need agent triage"
    )

    stage2_skipped = bool(needs_agent) and not api_key
    if stage2_skipped:
        emit(
            "[compliance-gate] CURSOR_API_KEY unset — skipping Stage 2; "
            "verdict-dependent findings downgrade to REVIEW"
        )

    total = len(needs_agent)
    agent_calls = 0
    for index, finding in enumerate(needs_agent, start=1):
        if api_key:
            emit(f"[compliance-gate] Stage 2 [{index}/{total}] {finding.package} {finding.id} …")
            verdict = agent_runner(finding, cwd, api_key)
            agent_calls += 1
            outcome = decide(finding, verdict, policy)
            results.append(FindingResult(finding, outcome, verdict))
            emit(
                f"[compliance-gate] Stage 2 [{index}/{total}] {finding.package} "
                f"{finding.id} → {outcome.value} ({_verdict_summary(finding, verdict)})"
            )
        else:
            # No key: fall back to a deterministic verdict-free decision.
            outcome = decide(finding, None, policy)
            results.append(_deterministic_result(finding, outcome, policy))

    counts: dict[Outcome, int] = {}
    for result in results:
        counts[result.outcome] = counts.get(result.outcome, 0) + 1

    return GateReport(
        results=results,
        policy_version=policy.policy_version,
        last_reviewed=policy.last_reviewed,
        stage2_skipped=stage2_skipped,
        agent_calls=agent_calls,
        counts=counts,
    )


# --- deterministic labelling -------------------------------------------------


def _deterministic_result(finding: Finding, outcome: Outcome, policy: Policy) -> FindingResult:
    """Build a verdict-free result, tagging why policy decided and whether to fold it."""
    reason, collapsible = _deterministic_reason(finding, outcome, policy)
    return FindingResult(finding, outcome, reason=reason, collapsible=collapsible)


def _deterministic_reason(finding: Finding, outcome: Outcome, policy: Policy) -> tuple[str, bool]:
    """Return a short policy rationale and whether the row is collapsible.

    Collapsible = permissive/allowlisted licence that PASSed; the reporter folds
    those into a single count. Everything copyleft/unknown (or any REVIEW/FAIL)
    keeps its own explained row.
    """

    if finding.kind == "cve":
        # Only reached when Stage 2 was skipped (no API key).
        return ("Stage 2 skipped (no API key) — conservative review", False)

    family = licence_family(finding.license or "", policy)
    model = policy.distribution_model.get(finding.ecosystem, "distributed")
    if family == "allowed":
        return ("permissive / allowlisted licence", outcome is Outcome.PASS)
    if family == "network_copyleft":
        return ("network-copyleft; hosting triggers the obligation", False)
    if family == "reciprocal":
        if model == "saas":
            return ("reciprocal copyleft, dormant under saas (nothing conveyed)", False)
        return ("reciprocal copyleft under a distributed artifact", False)
    if family == "review":
        return ("listed for mandatory human review", False)
    return ("unclassified licence — routed to human review", False)


# --- reporting ---------------------------------------------------------------

_ORDER = [Outcome.FAIL, Outcome.REVIEW, Outcome.PASS]


def render_report(report: GateReport) -> str:
    lines = [
        "Compliance gate report",
        f"  policy {report.policy_version} (last reviewed {report.last_reviewed})",
        f"  findings: {len(report.results)}"
        + "".join(f"  {o.value}={report.counts.get(o, 0)}" for o in _ORDER),
    ]
    if report.stage2_skipped:
        lines.append(
            "  NOTE: CURSOR_API_KEY unset — Stage 2 (agent) skipped; "
            "verdict-dependent findings downgraded to REVIEW."
        )

    for outcome in _ORDER:
        group = [r for r in report.results if r.outcome is outcome]
        if not group:
            continue
        lines.append(f"\n{outcome.value} ({len(group)}):")
        for result in sorted(group, key=lambda r: (r.finding.package, r.finding.id)):
            lines.append("  " + _render_finding(result))

    verdict = "FAIL" if report.exit_code == EXIT_GATE_FAIL else "PASS"
    lines.append(f"\nGate result: {verdict} (exit {report.exit_code})")
    if report.counts.get(Outcome.REVIEW, 0):
        lines.append("  (REVIEW items are advisory and do not fail the gate.)")
    return "\n".join(lines)


def _verdict_summary(finding: Finding, verdict: AgentVerdict) -> str:
    if finding.kind == "cve":
        return f"{verdict.reachability}/{verdict.scope}, {verdict.confidence} confidence"
    return f"obligation_triggers={verdict.obligation_triggers}, {verdict.confidence} confidence"


def _render_finding(result: FindingResult) -> str:
    f = result.finding
    ident = f"{f.package} {f.version or ''}".strip()
    if f.kind == "cve":
        detail = f"CVE {f.id}"
    else:
        detail = f"licence {f.license}"
    line = f"{ident} — {detail} [{f.ecosystem}]"
    verdict = result.verdict
    if verdict is not None:
        if verdict.rationale:
            line += f"\n      rationale: {verdict.rationale} (confidence: {verdict.confidence})"
        if verdict.mitigation:
            line += f"\n      mitigation: {verdict.mitigation}"
    return line


# --- markdown ----------------------------------------------------------------


def render_markdown(report: GateReport) -> str:
    """Triage-first Markdown: agent-gated CVEs/licences, then deterministic rows.

    Permissive allowlisted PASS findings are folded into one line so the report
    stays scannable; everything copyleft/unknown or non-PASS keeps its own row.
    """

    gate_result = "FAIL" if report.exit_code == EXIT_GATE_FAIL else "PASS"
    counts = " · ".join(f"{o.value} {report.counts.get(o, 0)}" for o in _ORDER)
    lines = [
        "# Compliance gate report",
        "",
        f"**Policy** {report.policy_version} (last reviewed {report.last_reviewed}) · "
        f"**Result: {gate_result} (exit {report.exit_code})** · "
        f"{len(report.results)} findings — {counts} · {report.agent_calls} agent call(s)",
    ]
    if report.stage2_skipped:
        lines += [
            "",
            "> **NOTE:** `CURSOR_API_KEY` unset — Stage 2 (agent) skipped; "
            "verdict-dependent findings downgraded to REVIEW.",
        ]

    agent = [r for r in report.results if r.agent_gated]
    det = [r for r in report.results if not r.agent_gated]
    agent_cves = sorted((r for r in agent if r.finding.kind == "cve"), key=_sortkey)
    agent_lics = sorted((r for r in agent if r.finding.kind == "licence"), key=_sortkey)

    lines += ["", f"## Agent-gated findings ({len(agent)})"]

    lines += ["", f"### CVEs ({len(agent_cves)})"]
    if agent_cves:
        lines += _md_table(
            ["Package", "CVE", "CVSS", "Reachability", "Outcome", "Confidence",
             "Mitigation", "Rationale"],
            [
                [
                    _pkg(r), r.finding.id, _dash(r.finding.cvss),
                    _dash(r.verdict.reachability), _outcome_md(r.outcome),
                    r.verdict.confidence, _dash(r.verdict.mitigation),
                    _dash(r.verdict.rationale),
                ]
                for r in agent_cves
            ],
        )
    else:
        lines += ["", "_None._"]

    lines += ["", f"### Licences ({len(agent_lics)})"]
    if agent_lics:
        lines += _md_table(
            ["Package", "Licence", "Ecosystem", "Obligation triggers", "Outcome",
             "Confidence", "Rationale"],
            [
                [
                    _pkg(r), _dash(r.finding.license), r.finding.ecosystem,
                    _dash(r.verdict.obligation_triggers), _outcome_md(r.outcome),
                    r.verdict.confidence, _dash(r.verdict.rationale),
                ]
                for r in agent_lics
            ],
        )
    else:
        lines += ["", "_None._"]

    det_explained = sorted((r for r in det if not r.collapsible), key=_sortkey)
    det_collapsed = [r for r in det if r.collapsible]
    lines += ["", f"## Deterministic findings ({len(det)})"]
    if det_explained:
        lines += _md_table(
            ["Package", "Licence", "Ecosystem", "Outcome", "Reason"],
            [
                [
                    _pkg(r),
                    _dash(r.finding.license if r.finding.kind == "licence" else r.finding.id),
                    r.finding.ecosystem, _outcome_md(r.outcome), _dash(r.reason),
                ]
                for r in det_explained
            ],
        )
    if det_collapsed:
        licences = ", ".join(sorted({r.finding.license or "—" for r in det_collapsed}))
        lines += [
            "",
            f"- **Permissive / allowlisted licences:** {len(det_collapsed)} dependencies "
            f"— PASS ({licences}).",
        ]
    if not det:
        lines += ["", "_None._"]

    if report.counts.get(Outcome.REVIEW, 0):
        lines += ["", "_REVIEW items are advisory and do not fail the gate._"]
    return "\n".join(lines) + "\n"


def _sortkey(result: FindingResult) -> tuple[str, str]:
    return (result.finding.package, result.finding.id)


def _pkg(result: FindingResult) -> str:
    f = result.finding
    return f"{f.package} {f.version}" if f.version else f.package


def _dash(value: object) -> str:
    return "—" if value is None or value == "" else str(value)


def _outcome_md(outcome: Outcome) -> str:
    return f"**{outcome.value}**" if outcome in (Outcome.FAIL, Outcome.REVIEW) else outcome.value


def _md_escape(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _md_table(headers: list[str], rows: list[list[object]]) -> list[str]:
    out = [
        "",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    out += ["| " + " | ".join(_md_escape(c) for c in row) + " |" for row in rows]
    return out


# --- json --------------------------------------------------------------------


def render_json(report: GateReport) -> str:
    """Machine-readable report (full finding list, no collapsing) for audit/queries."""
    payload = {
        "policy_version": report.policy_version,
        "last_reviewed": report.last_reviewed,
        "gate_result": "FAIL" if report.exit_code == EXIT_GATE_FAIL else "PASS",
        "exit_code": report.exit_code,
        "stage2_skipped": report.stage2_skipped,
        "agent_calls": report.agent_calls,
        "counts": {o.value: report.counts.get(o, 0) for o in _ORDER},
        "findings": [_finding_json(r) for r in report.results],
    }
    return json.dumps(payload, indent=2)


def _finding_json(result: FindingResult) -> dict:
    f = result.finding
    data: dict = {
        "package": f.package,
        "version": f.version,
        "ecosystem": f.ecosystem,
        "kind": f.kind,
        "outcome": result.outcome.value,
        "decision_path": "agent" if result.agent_gated else "deterministic",
    }
    if f.kind == "cve":
        data["cve"] = f.id
        data["cvss"] = f.cvss
    else:
        data["license"] = f.license
    if result.agent_gated:
        v = result.verdict
        data["verdict"] = {
            "reachability": v.reachability,
            "scope": v.scope,
            "obligation_triggers": v.obligation_triggers,
            "confidence": v.confidence,
            "rationale": v.rationale,
            "mitigation": v.mitigation,
        }
    else:
        data["reason"] = result.reason
    return data


_RENDERERS: dict[str, Callable[[GateReport], str]] = {
    "text": render_report,
    "markdown": render_markdown,
    "json": render_json,
}


# --- I/O layer ---------------------------------------------------------------


def run_gate(
    target: str | Path,
    policy_path: str | Path,
    *,
    api_key: Optional[str],
    fmt: str = "text",
    scanner: Optional[Callable[[str | Path, Policy], list[Finding]]] = None,
    agent_runner: Optional[AgentRunner] = None,
    progress: Optional[Progress] = None,
) -> int:
    """Run the full pipeline, print the report, and return an exit code.

    Maps the SDK's two failure modes distinctly: a thrown ``CursorAgentError``
    (run never started — auth/config/network) -> exit 1; an ``AgentRunError``
    (run started, failed mid-flight) -> exit 2.

    Progress lines go to stderr (``progress`` defaults to ``_stderr``) so the
    report stays the sole artifact on stdout.
    """

    scan = scanner or run_scanner
    run_agent = agent_runner or run_cursor_agent
    emit = progress if progress is not None else _stderr
    policy = load_policy(policy_path)

    emit(f"[compliance-gate] Stage 1: scanning {target} …")
    findings = scan(target, policy)
    emit(f"[compliance-gate] Stage 1: {len(findings)} finding(s) from osv-scanner")

    try:
        report = evaluate(
            findings,
            policy,
            cwd=target,
            api_key=api_key,
            agent_runner=run_agent,
            progress=emit,
        )
    except AgentRunError as err:
        print(f"[compliance-gate] agent run failed: {err}", file=sys.stderr)
        return EXIT_AGENT_ERROR
    except Exception as err:  # noqa: BLE001 - narrowed immediately below
        if _is_cursor_startup_error(err):
            print(f"[compliance-gate] agent did not start: {err}", file=sys.stderr)
            return EXIT_STARTUP_ERROR
        raise

    print(_RENDERERS[fmt](report))
    return report.exit_code


def _is_cursor_startup_error(err: BaseException) -> bool:
    try:
        from cursor_sdk import CursorAgentError
    except ImportError:
        return False
    return isinstance(err, CursorAgentError)


# --- CLI ---------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="compliance-gate",
        description=(
            "Two-stage dependency-compliance gate: osv-scanner finds candidates, "
            "Cursor SDK agents assess contextual reachability/obligation, and "
            "policy.yaml decides pass/fail."
        ),
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="Project path to scan (default: current directory).",
    )
    parser.add_argument(
        "--policy",
        default="compliance/policy.yaml",
        help="Path to the policy file (default: compliance/policy.yaml).",
    )
    parser.add_argument(
        "--format",
        choices=sorted(_RENDERERS),
        default="text",
        dest="fmt",
        help="Report format (default: text).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    api_key = os.environ.get("CURSOR_API_KEY")
    return run_gate(args.path, args.policy, api_key=api_key, fmt=args.fmt)


if __name__ == "__main__":
    sys.exit(main())
