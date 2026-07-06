"""Unit tests for the Stage 2 agent contract.

These cover the pure pieces that need no live SDK: ``parse_verdict`` (the text
fallback), ``_build_prompt``, the Pydantic verdict models, their generated tool
``input_schema``, and the ``submit_verdict`` capture callback. The networked
``run_cursor_agent`` is exercised via the mocked gate tests in Task 6.
"""

import pytest
from cursor_sdk import CursorAgentError
from pydantic import ValidationError

from compliance.agent import (
    SUBMIT_TOOL,
    AgentRunError,
    AgentVerdict,
    CveVerdictModel,
    LicenceVerdictModel,
    _build_prompt,
    _input_schema,
    _is_retryable_bridge_error,
    _VerdictCapture,
    parse_verdict,
    run_cursor_agent,
)
from compliance.models import Finding, Outcome
from compliance.policy import decide, load_policy


def cve(**kw) -> Finding:
    base = dict(
        id="CVE-2025-62727",
        package="starlette",
        ecosystem="python",
        kind="cve",
        version="0.47.1",
        cvss=7.5,
    )
    base.update(kw)
    return Finding(**base)


def licence(**kw) -> Finding:
    base = dict(
        id="LIC-openpgp",
        package="openpgp",
        ecosystem="npm",
        kind="licence",
        version="6.3.1",
        license="LGPL-3.0-or-later",
    )
    base.update(kw)
    return Finding(**base)


# --- CVE parsing -------------------------------------------------------------


def test_parse_cve_valid_reply():
    v = parse_verdict(
        cve(),
        '{"reachability":"not_reachable","scope":"prod","confidence":"high",'
        '"rationale":"multipart parser never invoked"}',
    )
    assert v.reachability == "not_reachable"
    assert v.scope == "prod"
    assert v.confidence == "high"
    assert v.mitigation is None


def test_parse_cve_tolerates_prose_and_code_fences():
    reply = (
        "Sure, here is my assessment:\n"
        '```json\n{"reachability":"reachable","scope":"prod","confidence":"high",'
        '"rationale":"host header path is live","mitigation":"upgrade starlette"}\n```'
    )
    v = parse_verdict(cve(), reply)
    assert v.reachability == "reachable"
    assert v.mitigation == "upgrade starlette"


def test_parse_cve_keeps_mitigation_only_when_reachable():
    v = parse_verdict(
        cve(),
        '{"reachability":"not_reachable","scope":"prod","confidence":"high",'
        '"rationale":"unused","mitigation":"upgrade anyway"}',
    )
    # Mitigation is meaningless for an unreachable CVE -> dropped.
    assert v.mitigation is None


def test_parse_cve_invalid_enum_falls_back_to_review():
    v = parse_verdict(cve(), '{"reachability":"maybe","scope":"prod"}')
    assert v.reachability == "unclear"
    assert v.confidence == "low"


def test_parse_cve_missing_json_falls_back_to_review():
    v = parse_verdict(cve(), "I could not determine reachability, sorry.")
    assert v.reachability == "unclear"
    assert v.confidence == "low"


def test_parse_cve_invalid_scope_defaults_to_prod():
    v = parse_verdict(
        cve(),
        '{"reachability":"reachable","scope":"staging","confidence":"high","rationale":"x"}',
    )
    assert v.scope == "prod"


def test_parse_cve_invalid_confidence_defaults_to_low():
    # A fail-worthy verdict must not clear the confidence floor on a garbled reply.
    v = parse_verdict(
        cve(),
        '{"reachability":"reachable","scope":"prod","confidence":"certain","rationale":"x"}',
    )
    assert v.confidence == "low"


# --- licence parsing ---------------------------------------------------------


def test_parse_licence_valid_reply():
    v = parse_verdict(
        licence(),
        '{"obligation_triggers":true,"scope":"prod","confidence":"medium",'
        '"rationale":"bundled into the browser artifact"}',
    )
    assert v.obligation_triggers is True
    assert v.confidence == "medium"


def test_parse_licence_non_bool_trigger_falls_back_to_review():
    v = parse_verdict(licence(), '{"obligation_triggers":"yes"}')
    assert v.obligation_triggers is True
    assert v.confidence == "low"


# --- prompts -----------------------------------------------------------------


def test_cve_prompt_directs_agent_to_submit_tool_and_read_only():
    prompt = _build_prompt(cve())
    assert SUBMIT_TOOL in prompt
    assert "reachability" in prompt
    assert "mitigation" in prompt
    assert "Do NOT edit" in prompt
    assert "CVE-2025-62727" in prompt


def test_licence_prompt_directs_agent_to_submit_tool():
    prompt = _build_prompt(licence())
    assert SUBMIT_TOOL in prompt
    assert "obligation_triggers" in prompt
    assert "distributed" in prompt
    assert "LGPL-3.0-or-later" in prompt


def test_agent_run_error_is_distinct_exception():
    assert issubclass(AgentRunError, RuntimeError)


# --- structured verdict schema + capture ------------------------------------


def test_cve_input_schema_requires_reachability_and_inlines_enum():
    schema = _input_schema(cve())
    assert schema["required"] == ["reachability"]
    assert schema["properties"]["reachability"]["enum"] == [
        "reachable",
        "likely_reachable",
        "unclear",
        "not_reachable",
    ]
    # Defaulted fields must not be required, so the agent can omit them.
    assert "scope" not in schema["required"]


def test_licence_input_schema_requires_obligation_triggers():
    schema = _input_schema(licence())
    assert schema["required"] == ["obligation_triggers"]
    assert schema["properties"]["obligation_triggers"]["type"] == "boolean"


def test_capture_records_valid_cve_verdict():
    cap = _VerdictCapture(cve())
    cap.execute(
        {
            "reachability": "reachable",
            "scope": "prod",
            "confidence": "high",
            "rationale": "host header path is live",
            "mitigation": "upgrade starlette to 0.47.2",
        }
    )
    assert cap.verdict is not None
    assert cap.verdict.reachability == "reachable"
    assert cap.verdict.mitigation == "upgrade starlette to 0.47.2"


def test_capture_keeps_first_successful_verdict_on_duplicate_submission():
    cap = _VerdictCapture(cve())
    cap.execute({"reachability": "reachable", "scope": "prod", "confidence": "high"})
    cap.execute({"reachability": "not_reachable", "scope": "dev", "confidence": "high"})

    assert cap.verdict is not None
    assert cap.verdict.reachability == "reachable"
    assert cap.verdict.scope == "prod"


def test_capture_keeps_most_conservative_cve_verdict_on_duplicate_submission():
    cap = _VerdictCapture(cve())
    cap.execute({"reachability": "not_reachable", "scope": "dev", "confidence": "high"})
    cap.execute({"reachability": "reachable", "scope": "prod", "confidence": "high"})

    assert cap.verdict is not None
    assert cap.verdict.reachability == "reachable"
    assert cap.verdict.scope == "prod"


def test_capture_keeps_cve_fail_confidence_when_reachability_increases():
    cap = _VerdictCapture(cve())
    cap.execute({"reachability": "likely_reachable", "scope": "prod", "confidence": "high"})
    cap.execute({"reachability": "reachable", "scope": "prod", "confidence": "low"})

    assert cap.verdict is not None
    assert cap.verdict.reachability == "reachable"
    assert cap.verdict.confidence == "high"
    policy = load_policy("compliance/policy.yaml")
    assert decide(cve(), cap.verdict, policy) is Outcome.FAIL


def test_capture_does_not_synthesize_cve_fail_from_ignored_duplicates():
    cap = _VerdictCapture(cve())
    cap.execute({"reachability": "reachable", "scope": "dev", "confidence": "high"})
    cap.execute({"reachability": "not_reachable", "scope": "prod", "confidence": "high"})

    assert cap.verdict is not None
    policy = load_policy("compliance/policy.yaml")
    assert decide(cve(), cap.verdict, policy) is Outcome.PASS


def test_capture_drops_mitigation_when_not_reachable():
    cap = _VerdictCapture(cve())
    cap.execute(
        {
            "reachability": "not_reachable",
            "rationale": "vulnerable parser never invoked",
            "mitigation": "upgrade anyway",
        }
    )
    assert cap.verdict is not None
    assert cap.verdict.mitigation is None


def test_capture_defaults_optional_fields():
    cap = _VerdictCapture(cve())
    cap.execute({"reachability": "unclear"})
    assert cap.verdict is not None
    assert cap.verdict.scope == "prod"
    assert cap.verdict.confidence == "medium"


def test_capture_raises_on_invalid_enum_so_agent_can_retry():
    cap = _VerdictCapture(cve())
    with pytest.raises(ValidationError):
        cap.execute({"reachability": "maybe"})
    assert cap.verdict is None


def test_capture_raises_when_required_field_missing():
    cap = _VerdictCapture(licence())
    with pytest.raises(ValidationError):
        cap.execute({"scope": "prod"})
    assert cap.verdict is None


def test_capture_records_valid_licence_verdict():
    cap = _VerdictCapture(licence())
    cap.execute(
        {
            "obligation_triggers": True,
            "scope": "prod",
            "confidence": "medium",
            "rationale": "bundled into the browser artifact",
        }
    )
    assert cap.verdict is not None
    assert cap.verdict.obligation_triggers is True


def test_capture_keeps_most_conservative_licence_verdict_on_duplicate_submission():
    cap = _VerdictCapture(licence())
    cap.execute({"obligation_triggers": False, "scope": "dev", "confidence": "high"})
    cap.execute({"obligation_triggers": True, "scope": "prod", "confidence": "high"})

    assert cap.verdict is not None
    assert cap.verdict.obligation_triggers is True
    assert cap.verdict.scope == "prod"


def test_cve_and_licence_models_are_distinct():
    assert set(CveVerdictModel.model_fields) >= {"reachability", "mitigation"}
    assert "obligation_triggers" in LicenceVerdictModel.model_fields
    assert "reachability" not in LicenceVerdictModel.model_fields


# --- transient bridge-startup retry -----------------------------------------


def _token_error(flag: str = "tool") -> CursorAgentError:
    # Mirrors the vendored bridge's arg-parser failure when the random callback
    # auth token happens to start with "-".
    return CursorAgentError(
        "Bridge exited before discovery with status 1: cursor-sdk-bridge failed: "
        f"Error: Missing value for --{flag}-callback-auth-token"
    )


def test_bridge_tool_token_error_is_retryable():
    assert _is_retryable_bridge_error(_token_error("tool")) is True


def test_bridge_store_token_error_is_retryable():
    assert _is_retryable_bridge_error(_token_error("store")) is True


def test_other_cursor_agent_error_is_not_retryable():
    assert _is_retryable_bridge_error(CursorAgentError("401 unauthorized: bad api key")) is False


def test_non_cursor_error_with_same_text_is_not_retryable():
    # Only the SDK's own startup error type qualifies; look-alike text does not.
    assert (
        _is_retryable_bridge_error(RuntimeError("Missing value for --tool-callback-auth-token"))
        is False
    )


def test_run_cursor_agent_retries_transient_bridge_error(monkeypatch):
    verdict = AgentVerdict(reachability="not_reachable", confidence="high")
    calls = {"n": 0}

    def fake_once(finding, cwd, api_key, *, model):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _token_error()
        return verdict

    monkeypatch.setattr("compliance.agent._prompt_agent_once", fake_once)
    result = run_cursor_agent(cve(), ".", "k", max_attempts=3)
    assert result is verdict
    assert calls["n"] == 3


def test_run_cursor_agent_gives_up_after_max_attempts(monkeypatch):
    calls = {"n": 0}

    def fake_once(finding, cwd, api_key, *, model):
        calls["n"] += 1
        raise _token_error()

    monkeypatch.setattr("compliance.agent._prompt_agent_once", fake_once)
    with pytest.raises(CursorAgentError):
        run_cursor_agent(cve(), ".", "k", max_attempts=3)
    assert calls["n"] == 3


def test_run_cursor_agent_does_not_retry_non_transient_error(monkeypatch):
    calls = {"n": 0}

    def fake_once(finding, cwd, api_key, *, model):
        calls["n"] += 1
        raise CursorAgentError("401 unauthorized")

    monkeypatch.setattr("compliance.agent._prompt_agent_once", fake_once)
    with pytest.raises(CursorAgentError):
        run_cursor_agent(cve(), ".", "k", max_attempts=3)
    assert calls["n"] == 1


def test_run_cursor_agent_does_not_retry_agent_run_error(monkeypatch):
    # AgentRunError = run started then failed mid-flight; retrying is wrong.
    calls = {"n": 0}

    def fake_once(finding, cwd, api_key, *, model):
        calls["n"] += 1
        raise AgentRunError("run failed mid-flight")

    monkeypatch.setattr("compliance.agent._prompt_agent_once", fake_once)
    with pytest.raises(AgentRunError):
        run_cursor_agent(cve(), ".", "k", max_attempts=3)
    assert calls["n"] == 1
