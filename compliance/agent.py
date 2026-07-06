"""Stage 2: per-finding Cursor SDK agent triage.

Defines the enumerated agent-verdict contract (consumed by ``policy.decide``) and
``run_cursor_agent`` — one throwaway ``Agent.prompt(mode="plan", local=...)`` per
finding. This module is the single seam where the local vs cloud runtime is
chosen; ``mode="plan"`` keeps the agent read-only (assessment, never edits).

The agent returns its verdict by **calling a ``submit_verdict`` custom tool** whose
``input_schema`` is generated from a Pydantic model. This makes the model emit
schema-shaped tool arguments (validated by Pydantic in the callback) instead of
free-text JSON we have to scrape — a Pydantic ``ValidationError`` is handed back to
the agent so it can self-correct. Parsing the final text is only a fallback for when
the agent finishes without calling the tool; either way, an unusable response coerces
to ``AgentVerdict.needs_review`` (never a silent PASS).
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, get_args

from pydantic import BaseModel

from compliance.models import Confidence, Finding, Reachability, Scope

_REACHABILITY = frozenset(get_args(Reachability))
_SCOPE = frozenset(get_args(Scope))
_CONFIDENCE = frozenset(get_args(Confidence))
_REACHABLE = {"reachable", "likely_reachable"}
_REACHABILITY_RANK: dict[Optional[Reachability], int] = {
    None: -1,
    "not_reachable": 0,
    "unclear": 1,
    "likely_reachable": 2,
    "reachable": 3,
}
_SCOPE_RANK: dict[Optional[Scope], int] = {
    None: -1,
    "dev": 0,
    "test": 0,
    "build": 0,
    "prod": 1,
}
_CONFIDENCE_RANK: dict[Confidence, int] = {"low": 0, "medium": 1, "high": 2}
_IGNORED_SCOPES = {"dev", "test", "build"}

_DEFAULT_MODEL = "composer-2.5"
SUBMIT_TOOL = "submit_verdict"

# Fresh throwaway bridge per finding, so retries are cheap and independent.
_MAX_AGENT_ATTEMPTS = 3

# The vendored SDK bridge's arg parser rejects any value that starts with "-"
# (it mistakes it for the next flag). The per-launch callback auth token is a
# random ``secrets.token_urlsafe`` string, so ~1 token in 64 starts with "-" and
# the bridge dies at startup with "Missing value for --<tool|store>-callback-
# auth-token" before the agent ever runs. A fresh launch draws a new token, so
# this is transient and worth retrying rather than aborting the whole gate.
_RETRYABLE_BRIDGE_ERROR_RE = re.compile(r"Missing value for --\S*callback-auth-token")


class AgentRunError(RuntimeError):
    """The agent run started but failed mid-flight (``result.status == 'error'``).

    Distinct from ``cursor_sdk.CursorAgentError`` (which means the run never
    started); the gate maps the two to different exit codes.
    """


@dataclass
class AgentVerdict:
    """Structured verdict returned by the triage agent.

    CVE findings populate ``reachability`` + ``scope``; licence findings populate
    ``obligation_triggers``. ``confidence`` and ``rationale`` apply to both.
    ``mitigation`` is advisory (surfaced in the report, never changes the verdict)
    and is populated only when a CVE is judged reachable/likely_reachable.
    """

    reachability: Optional[Reachability] = None
    scope: Optional[Scope] = None
    obligation_triggers: Optional[bool] = None
    confidence: Confidence = "medium"
    rationale: str = ""
    mitigation: Optional[str] = None

    @classmethod
    def needs_review(cls, rationale: str = "unparseable agent response") -> "AgentVerdict":
        """Conservative fallback for unparseable/out-of-enum agent output.

        Never a silent pass: coerces CVEs to ``unclear`` and licences to
        ``obligation_triggers=True`` at ``low`` confidence, so the finding lands
        in REVIEW rather than PASS.
        """

        return cls(
            reachability="unclear",
            scope="prod",
            obligation_triggers=True,
            confidence="low",
            rationale=rationale,
        )


# --- structured verdict contract (Pydantic) ---------------------------------


class CveVerdictModel(BaseModel):
    """Schema the agent's ``submit_verdict`` tool call must satisfy for a CVE."""

    reachability: Reachability
    scope: Scope = "prod"
    confidence: Confidence = "medium"
    rationale: str = ""
    mitigation: Optional[str] = None


class LicenceVerdictModel(BaseModel):
    """Schema the agent's ``submit_verdict`` tool call must satisfy for a licence."""

    obligation_triggers: bool
    scope: Scope = "prod"
    confidence: Confidence = "medium"
    rationale: str = ""


def _verdict_from_cve(model: CveVerdictModel) -> AgentVerdict:
    # Mitigation is meaningless unless the CVE is actually reachable.
    mitigation = model.mitigation if model.reachability in _REACHABLE else None
    return AgentVerdict(
        reachability=model.reachability,
        scope=model.scope,
        confidence=model.confidence,
        rationale=model.rationale,
        mitigation=mitigation,
    )


def _verdict_from_licence(model: LicenceVerdictModel) -> AgentVerdict:
    return AgentVerdict(
        obligation_triggers=model.obligation_triggers,
        scope=model.scope,
        confidence=model.confidence,
        rationale=model.rationale,
    )


def _input_schema(finding: Finding) -> dict:
    model = CveVerdictModel if finding.kind == "cve" else LicenceVerdictModel
    return model.model_json_schema()


@dataclass
class _VerdictCapture:
    """``submit_verdict`` tool callback: validates args and stashes the verdict.

    Raising ``ValidationError`` here is deliberate — the SDK returns the error to
    the agent as a failed tool call, so it can correct its arguments and call
    again, instead of us silently accepting garbage.
    """

    finding: Finding
    verdict: Optional[AgentVerdict] = None

    def execute(self, args: dict, ctx: object = None) -> str:
        if self.finding.kind == "cve":
            verdict = _verdict_from_cve(CveVerdictModel.model_validate(args))
        else:
            verdict = _verdict_from_licence(LicenceVerdictModel.model_validate(args))
        if self.verdict is not None:
            self.verdict = _merge_duplicate_verdict(self.finding, self.verdict, verdict)
            return "verdict merged"
        self.verdict = verdict
        return "verdict recorded"


def _merge_duplicate_verdict(
    finding: Finding, current: AgentVerdict, incoming: AgentVerdict
) -> AgentVerdict:
    """Merge duplicate valid tool calls without dropping the riskier signal."""

    if finding.kind == "cve":
        return _merge_cve_verdict(current, incoming)
    return _merge_licence_verdict(current, incoming)


def _merge_cve_verdict(current: AgentVerdict, incoming: AgentVerdict) -> AgentVerdict:
    verdicts = (current, incoming)
    policy_rank = max(_cve_policy_rank(verdict) for verdict in verdicts)
    decisive = [verdict for verdict in verdicts if _cve_policy_rank(verdict) == policy_rank]

    if policy_rank == 0:
        # Both submissions are ignored by policy for different reasons. Pick one
        # coherent verdict rather than synthesizing e.g. reachable + prod.
        selected = max(decisive, key=_cve_informative_key)
        return AgentVerdict(
            reachability=selected.reachability,
            scope=selected.scope,
            confidence=selected.confidence,
            rationale=_merge_rationale(current, incoming),
            mitigation=selected.mitigation,
        )

    reachability = max(
        (verdict.reachability for verdict in decisive),
        key=lambda value: _REACHABILITY_RANK[value],
    )
    scope = max((verdict.scope for verdict in decisive), key=lambda value: _SCOPE_RANK[value])
    confidence = max(decisive, key=lambda verdict: _CONFIDENCE_RANK[verdict.confidence]).confidence
    mitigation = _merge_mitigation(reachability, *decisive)
    return AgentVerdict(
        reachability=reachability,
        scope=scope,
        confidence=confidence,
        rationale=_merge_rationale(current, incoming),
        mitigation=mitigation,
    )


def _cve_policy_rank(verdict: AgentVerdict) -> int:
    scope = verdict.scope or "prod"
    if scope in _IGNORED_SCOPES or verdict.reachability == "not_reachable":
        return 0
    if verdict.reachability in _REACHABLE:
        return 2
    return 1


def _cve_informative_key(verdict: AgentVerdict) -> tuple[int, int, int]:
    return (
        _REACHABILITY_RANK[verdict.reachability],
        _SCOPE_RANK[verdict.scope],
        _CONFIDENCE_RANK[verdict.confidence],
    )


def _merge_licence_verdict(current: AgentVerdict, incoming: AgentVerdict) -> AgentVerdict:
    obligation_triggers = (
        current.obligation_triggers is True or incoming.obligation_triggers is True
    )
    scope = max((current.scope, incoming.scope), key=lambda value: _SCOPE_RANK[value])
    decisive = [
        verdict
        for verdict in (current, incoming)
        if verdict.obligation_triggers is obligation_triggers
    ] or [current, incoming]
    confidence = max(decisive, key=lambda verdict: _CONFIDENCE_RANK[verdict.confidence]).confidence
    return AgentVerdict(
        scope=scope,
        obligation_triggers=obligation_triggers,
        confidence=confidence,
        rationale=_merge_rationale(current, incoming),
    )


def _merge_mitigation(
    reachability: Optional[Reachability], *verdicts: AgentVerdict
) -> Optional[str]:
    if reachability not in _REACHABLE:
        return None
    for verdict in reversed(verdicts):
        if verdict.reachability == reachability and verdict.mitigation:
            return verdict.mitigation
    return None


def _merge_rationale(current: AgentVerdict, incoming: AgentVerdict) -> str:
    rationales = []
    for rationale in (current.rationale, incoming.rationale):
        if rationale and rationale not in rationales:
            rationales.append(rationale)
    return " / ".join(rationales)


# --- runner ------------------------------------------------------------------


def run_cursor_agent(
    finding: Finding,
    cwd: str | Path,
    api_key: str,
    *,
    model: str = _DEFAULT_MODEL,
    max_attempts: int = _MAX_AGENT_ATTEMPTS,
) -> AgentVerdict:
    """Assess one finding with a throwaway read-only agent and return its verdict.

    Delegates each attempt to :func:`_prompt_agent_once`. Only the transient
    SDK-bridge auth-token startup bug (see :func:`_is_retryable_bridge_error`) is
    retried — up to ``max_attempts`` fresh launches — because one unlucky token
    would otherwise abort the entire gate. All other failures propagate on the
    first occurrence, preserving the SDK's two-failure model:

    * ``cursor_sdk.CursorAgentError`` (run never started — auth/config/network)
      propagates to the caller unchanged.
    * ``result.status == "error"`` (run started, failed mid-flight) raises
      ``AgentRunError``.

    Any unusable response is coerced to ``AgentVerdict.needs_review`` so a broken
    agent can never silently PASS.
    """

    for attempt in range(1, max_attempts + 1):
        try:
            return _prompt_agent_once(finding, cwd, api_key, model=model)
        except Exception as err:  # noqa: BLE001 - re-raised unless known-transient
            if attempt < max_attempts and _is_retryable_bridge_error(err):
                print(
                    f"[compliance-gate] bridge failed to start for {finding.id} "
                    f"(attempt {attempt}/{max_attempts}), retrying: {err}",
                    file=sys.stderr,
                )
                continue
            raise
    raise AssertionError("unreachable: retry loop always returns or raises")  # pragma: no cover


def _prompt_agent_once(
    finding: Finding,
    cwd: str | Path,
    api_key: str,
    *,
    model: str,
) -> AgentVerdict:
    """One throwaway ``Agent.prompt`` run for ``finding``; no retry.

    Runs in ``mode="plan"`` against ``cwd`` (local runtime — the single seam where
    local↔cloud is chosen) so the agent can inspect the code but never edits it.
    The agent reports via the ``submit_verdict`` custom tool (schema-validated by
    ``_VerdictCapture``); if it finishes without calling the tool, we fall back to
    parsing any JSON in its final text.
    """

    # Imported lazily so importing this module (e.g. for ``AgentVerdict``) never
    # requires the optional ``cursor-sdk`` dependency to be installed.
    from cursor_sdk import Agent, AgentOptions, CustomTool, LocalAgentOptions

    capture = _VerdictCapture(finding)
    tool = CustomTool(
        execute=capture.execute,
        description="Record your final compliance verdict for the finding under review.",
        input_schema=_input_schema(finding),
    )
    result = Agent.prompt(
        _build_prompt(finding),
        AgentOptions(
            api_key=api_key,
            model=model,
            mode="plan",
            local=LocalAgentOptions(cwd=str(cwd), custom_tools={SUBMIT_TOOL: tool}),
        ),
    )
    if result.status == "error":
        raise AgentRunError(
            f"agent run failed for {finding.id} (run {result.id}, status={result.status})"
        )
    if capture.verdict is not None:
        return capture.verdict
    # Agent finished without calling the tool — salvage any JSON it printed.
    return parse_verdict(finding, result.result or "")


def _is_retryable_bridge_error(err: BaseException) -> bool:
    """True only for the transient SDK-bridge auth-token startup bug.

    Requires a ``cursor_sdk.CursorAgentError`` (run never started) whose message
    matches the bridge's "Missing value for --...-callback-auth-token" arg-parse
    failure. Genuine startup failures (bad key, network) and mid-flight
    ``AgentRunError``s deliberately do not qualify, so they surface immediately.
    """

    try:
        from cursor_sdk import CursorAgentError
    except ImportError:  # pragma: no cover - SDK is a hard dep for Stage 2
        return False
    if not isinstance(err, CursorAgentError):
        return False
    return _RETRYABLE_BRIDGE_ERROR_RE.search(str(err)) is not None


# --- prompts -----------------------------------------------------------------


def _build_prompt(finding: Finding) -> str:
    if finding.kind == "cve":
        return _cve_prompt(finding)
    return _licence_prompt(finding)


def _cve_prompt(finding: Finding) -> str:
    cvss = finding.cvss if finding.cvss is not None else "unknown"
    version = finding.version or ""
    return (
        "You are a security compliance analyst reviewing a dependency "
        "vulnerability. Investigate this repository (read-only) and judge whether "
        "the flagged vulnerability actually matters here. Do NOT edit any files.\n\n"
        f"Vulnerability: {finding.id}\n"
        f"Package: {finding.package} {version} ({finding.ecosystem})\n"
        f"CVSS: {cvss}\n\n"
        "Decide:\n"
        "- reachability: is the vulnerable code path reachable from this "
        "project's own code (directly or transitively)? One of reachable, "
        "likely_reachable, unclear, not_reachable.\n"
        "- scope: is this dependency used in production, or only for "
        "dev/test/build? One of prod, dev, test, build.\n"
        "- confidence: high, medium, or low.\n"
        "- rationale: one or two sentences citing files/symbols.\n"
        "- mitigation: if reachable or likely_reachable, give one concrete "
        "remediation (a version to upgrade to, config/middleware to add, or a "
        "usage to avoid); otherwise omit it.\n\n"
        f"When you have decided, report your verdict by calling the `{SUBMIT_TOOL}` "
        "tool with those fields. Report ONLY via that tool — do not write the "
        "verdict as prose."
    )


def _licence_prompt(finding: Finding) -> str:
    version = finding.version or ""
    return (
        "You are a software licence compliance analyst. This project ships its "
        f"{finding.ecosystem} artifact to users (distribution model: distributed). "
        "Investigate this repository (read-only) and judge whether the copyleft "
        "obligations of a dependency's licence are actually triggered. Do NOT edit "
        "any files.\n\n"
        f"Package: {finding.package} {version} ({finding.ecosystem})\n"
        f"Licence: {finding.license}\n\n"
        f"Decide whether the obligation is triggered: is {finding.package} "
        "incorporated into the shipped artifact and used in a triggering way "
        "(linking/modification/conveyance), versus dev/build-only use that does "
        "not trigger it?\n\n"
        "Provide: obligation_triggers (true/false), scope (prod|dev|test|build), "
        "confidence (high|medium|low), and rationale (one or two sentences).\n\n"
        f"When you have decided, report your verdict by calling the `{SUBMIT_TOOL}` "
        "tool with those fields. Report ONLY via that tool — do not write the "
        "verdict as prose."
    )


# --- parsing -----------------------------------------------------------------


def parse_verdict(finding: Finding, text: str) -> AgentVerdict:
    """Strictly parse the agent's JSON reply into an ``AgentVerdict``.

    Decisive fields (``reachability`` for CVEs, ``obligation_triggers`` for
    licences) must be present and in-enum, otherwise the result is
    ``AgentVerdict.needs_review`` — never a silent PASS.
    """

    data = _extract_json(text)
    if data is None:
        return AgentVerdict.needs_review("no JSON object in agent response")
    if finding.kind == "cve":
        return _parse_cve(data)
    return _parse_licence(data)


def _parse_cve(data: dict) -> AgentVerdict:
    reachability = data.get("reachability")
    if reachability not in _REACHABILITY:
        return AgentVerdict.needs_review(f"invalid reachability: {reachability!r}")
    mitigation = data.get("mitigation")
    mitigation = str(mitigation) if mitigation and reachability in _REACHABLE else None
    return AgentVerdict(
        reachability=reachability,
        scope=_coerce_scope(data.get("scope")),
        confidence=_coerce_confidence(data.get("confidence")),
        rationale=str(data.get("rationale", "")),
        mitigation=mitigation,
    )


def _parse_licence(data: dict) -> AgentVerdict:
    triggers = data.get("obligation_triggers")
    if not isinstance(triggers, bool):
        return AgentVerdict.needs_review(f"invalid obligation_triggers: {triggers!r}")
    return AgentVerdict(
        obligation_triggers=triggers,
        scope=_coerce_scope(data.get("scope")),
        confidence=_coerce_confidence(data.get("confidence")),
        rationale=str(data.get("rationale", "")),
    )


def _coerce_scope(value: object) -> Scope:
    return value if value in _SCOPE else "prod"  # type: ignore[return-value]


def _coerce_confidence(value: object) -> Confidence:
    # Unknown confidence is treated as low so a fail-worthy verdict cannot clear
    # the policy confidence floor on a malformed reply.
    return value if value in _CONFIDENCE else "low"  # type: ignore[return-value]


def _extract_json(text: str) -> Optional[dict]:
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        parsed = json.loads(candidate[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None
