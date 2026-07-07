"""Tests for audit event mapping."""

from audit.events import (
    AGENT_COMPLETED,
    AGENT_RESPONDED,
    FILE_CHANGED,
    MERGE_COMPLETED,
    REVIEW_COMPLETED,
    SUBAGENT_STARTED,
    TOOL_USED,
    WORK_INTENDED,
    map_hook_payload,
    merge_event,
    review_event,
)


def test_map_before_submit_prompt():
    payload = {
        "conversation_id": "conv-1",
        "generation_id": "gen-1",
        "prompt": "Add status filter",
        "workspace_roots": ["/repo"],
    }
    name, props = map_hook_payload("beforeSubmitPrompt", payload)
    assert name == WORK_INTENDED
    assert props["session_id"] == "conv-1"
    assert props["prompt"] == "Add status filter"
    assert props["workspace"] == "/repo"


def test_map_captures_agent_and_user_identity():
    """Every event records who instructed the work and which agent ran it."""
    payload = {
        "conversation_id": "conv-1",
        "generation_id": "gen-1",
        "prompt": "Add status filter",
        "user_email": "dev@example.com",
        "model": "claude-opus-4.8",
        "model_id": "anthropic/claude-opus-4-8",
        "cursor_version": "1.7.3",
        "workspace_roots": ["/repo"],
    }
    _, props = map_hook_payload("beforeSubmitPrompt", payload)
    assert props["user_email"] == "dev@example.com"
    assert props["agent_model"] == "claude-opus-4.8"
    assert props["agent_model_id"] == "anthropic/claude-opus-4-8"
    assert props["cursor_version"] == "1.7.3"


def test_agent_and_user_identity_present_on_all_events():
    payload = {
        "conversation_id": "conv-1",
        "user_email": "dev@example.com",
        "model": "gpt-5.5",
        "command": "pytest -q",
        "file_path": "app/main.py",
    }
    for hook in ("beforeShellExecution", "afterFileEdit", "afterAgentResponse", "stop"):
        _, props = map_hook_payload(hook, payload)
        assert props["user_email"] == "dev@example.com"
        assert props["agent_model"] == "gpt-5.5"


def test_identity_fields_default_to_none_when_absent():
    payload = {"conversation_id": "conv-1", "prompt": "hi"}
    _, props = map_hook_payload("beforeSubmitPrompt", payload)
    assert props["user_email"] is None
    assert props["agent_model"] is None
    assert props["agent_model_id"] is None


def test_map_before_shell_execution():
    payload = {
        "conversation_id": "conv-1",
        "command": "pytest -q",
    }
    name, props = map_hook_payload("beforeShellExecution", payload)
    assert name == TOOL_USED
    assert props["tool_type"] == "shell"
    assert props["command"] == "pytest -q"


def test_map_after_file_edit():
    payload = {
        "conversation_id": "conv-1",
        "file_path": "app/main.py",
    }
    name, props = map_hook_payload("afterFileEdit", payload)
    assert name == FILE_CHANGED
    assert props["file_path"] == "app/main.py"


def test_map_after_agent_response():
    payload = {
        "conversation_id": "conv-1",
        "generation_id": "gen-1",
        "text": "Fixed the XSS by escaping tool_name.",
    }
    name, props = map_hook_payload("afterAgentResponse", payload)
    assert name == AGENT_RESPONDED
    assert props["response"] == "Fixed the XSS by escaping tool_name."
    assert "truncated" not in props


def test_map_after_agent_response_truncates_long_text():
    payload = {"conversation_id": "conv-1", "text": "x" * 20_000}
    _, props = map_hook_payload("afterAgentResponse", payload)
    assert len(props["response"]) == 16_000
    assert props["truncated"] is True


def test_map_stop():
    payload = {"conversation_id": "conv-1", "status": "completed"}
    name, props = map_hook_payload("stop", payload)
    assert name == AGENT_COMPLETED
    assert props["status"] == "completed"


def test_map_subagent_start():
    payload = {
        "conversation_id": "parent-conv",
        "generation_id": "gen-1",
        "parent_conversation_id": "parent-conv",
        "subagent_id": "child-sub-1",
        "subagent_type": "cursor-guide",
        "subagent_model": "claude-sonnet-4",
        "task": "Look up hook docs",
        "tool_call_id": "tc-99",
        "is_parallel_worker": False,
        "user_email": "dev@example.com",
        "model": "default",
    }
    name, props = map_hook_payload("subagentStart", payload)
    assert name == SUBAGENT_STARTED
    assert props["session_id"] == "parent-conv"
    assert props["parent_session_id"] == "parent-conv"
    assert props["subagent_session_id"] == "child-sub-1"
    assert props["subagent_type"] == "cursor-guide"
    assert props["subagent_model"] == "claude-sonnet-4"
    assert props["task"] == "Look up hook docs"
    assert props["tool_call_id"] == "tc-99"
    assert props["is_parallel_worker"] is False


def test_review_event():
    name, props = review_event(reviewer="alice", ref="feature/foo", decision="approved")
    assert name == REVIEW_COMPLETED
    assert props["reviewer"] == "alice"


def test_merge_event():
    name, props = merge_event(merged_by="bob", ref="main", sha="abc123")
    assert name == MERGE_COMPLETED
    assert props["sha"] == "abc123"
