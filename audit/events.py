"""Event vocabulary and Cursor hook payload → Runlayer event mapping."""

from __future__ import annotations

from typing import Any

# Custom development-work events for the demo viewer.
WORK_INTENDED = "dev.work.intended"
TOOL_USED = "dev.tool.used"
FILE_CHANGED = "dev.file.changed"
AGENT_COMPLETED = "dev.agent.completed"
AGENT_RESPONDED = "dev.agent.responded"
SUBAGENT_STARTED = "dev.subagent.started"
REVIEW_COMPLETED = "dev.review.completed"
MERGE_COMPLETED = "dev.merge.completed"
GATE_COMPLETED = "dev.gate.completed"
PR_UPDATED = "dev.pr.updated"

SOURCE_MANUAL_CLI = "manual_cli"

# Cap stored assistant text so a single turn cannot balloon the append-only log.
_MAX_RESPONSE_CHARS = 16_000

CURSOR_HOOK_TO_EVENT: dict[str, str] = {
    "beforeSubmitPrompt": WORK_INTENDED,
    "beforeShellExecution": TOOL_USED,
    "beforeMCPExecution": TOOL_USED,
    "afterFileEdit": FILE_CHANGED,
    "afterAgentResponse": AGENT_RESPONDED,
    "subagentStart": SUBAGENT_STARTED,
    "stop": AGENT_COMPLETED,
}


def _session_id(payload: dict[str, Any]) -> str | None:
    return payload.get("conversation_id") or payload.get("session_id")


def _generation_id(payload: dict[str, Any]) -> str | None:
    return payload.get("generation_id")


def _workspace(payload: dict[str, Any]) -> str | None:
    roots = payload.get("workspace_roots")
    if isinstance(roots, list) and roots:
        return str(roots[0])
    return payload.get("cwd")


def _user_email(payload: dict[str, Any]) -> str | None:
    """The human who instructed the work (Cursor hook payload field)."""
    return payload.get("user_email")


def _agent_model(payload: dict[str, Any]) -> str | None:
    """Which agent/model performed the work.

    Cursor hook payloads have no dedicated agent id; the model name is the
    closest stable identifier of the agent doing the work.
    """
    return payload.get("model")


def _agent_model_id(payload: dict[str, Any]) -> str | None:
    return payload.get("model_id")


def map_hook_payload(hook_event: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Map a Cursor hook event + stdin JSON to (event_name, properties)."""
    event_name = CURSOR_HOOK_TO_EVENT.get(hook_event)
    if event_name is None:
        return None

    session = _session_id(payload)
    base: dict[str, Any] = {
        "hook_event": hook_event,
        "session_id": session,
        "generation_id": _generation_id(payload),
        "workspace": _workspace(payload),
        "user_email": _user_email(payload),
        "agent_model": _agent_model(payload),
        "agent_model_id": _agent_model_id(payload),
        "cursor_version": payload.get("cursor_version"),
    }

    if hook_event == "beforeSubmitPrompt":
        base["prompt"] = payload.get("prompt") or payload.get("user_prompt") or ""
        return WORK_INTENDED, base

    if hook_event == "beforeShellExecution":
        base["tool_name"] = "Shell"
        base["tool_type"] = "shell"
        base["command"] = payload.get("command") or payload.get("full_command") or ""
        return TOOL_USED, base

    if hook_event == "beforeMCPExecution":
        base["tool_name"] = payload.get("tool_name") or payload.get("mcp_tool") or "MCP"
        base["tool_type"] = "mcp"
        base["command"] = payload.get("command") or payload.get("url") or ""
        return TOOL_USED, base

    if hook_event == "afterFileEdit":
        base["file_path"] = payload.get("file_path") or payload.get("path") or ""
        return FILE_CHANGED, base

    if hook_event == "afterAgentResponse":
        text = str(payload.get("text") or payload.get("response") or "")
        if len(text) > _MAX_RESPONSE_CHARS:
            base["response"] = text[:_MAX_RESPONSE_CHARS]
            base["truncated"] = True
        else:
            base["response"] = text
        return AGENT_RESPONDED, base

    if hook_event == "stop":
        base["status"] = payload.get("status") or "completed"
        return AGENT_COMPLETED, base

    if hook_event == "subagentStart":
        parent = payload.get("parent_conversation_id")
        subagent_id = payload.get("subagent_id")
        base["session_id"] = parent or base.get("session_id")
        base["parent_session_id"] = parent
        base["subagent_session_id"] = subagent_id
        base["subagent_type"] = payload.get("subagent_type")
        base["subagent_model"] = payload.get("subagent_model") or payload.get("model")
        base["task"] = payload.get("task") or ""
        base["tool_call_id"] = payload.get("tool_call_id")
        base["is_parallel_worker"] = payload.get("is_parallel_worker")
        base["git_branch"] = payload.get("git_branch")
        return SUBAGENT_STARTED, base

    return event_name, base


def review_event(
    *,
    reviewer: str,
    ref: str,
    decision: str,
    session_id: str | None = None,
    source: str = SOURCE_MANUAL_CLI,
    **extra: Any,
) -> tuple[str, dict[str, Any]]:
    props: dict[str, Any] = {
        "reviewer": reviewer,
        "ref": ref,
        "decision": decision,
        "session_id": session_id,
        "source": source,
        **extra,
    }
    return REVIEW_COMPLETED, props


def merge_event(
    *,
    merged_by: str,
    ref: str,
    sha: str,
    session_id: str | None = None,
    source: str = SOURCE_MANUAL_CLI,
    **extra: Any,
) -> tuple[str, dict[str, Any]]:
    props: dict[str, Any] = {
        "merged_by": merged_by,
        "ref": ref,
        "sha": sha,
        "session_id": session_id,
        "source": source,
        **extra,
    }
    return MERGE_COMPLETED, props


def gate_event(
    *,
    gate_name: str,
    gate_category: str,
    conclusion: str | None = None,
    source: str = "github_webhook",
    **extra: Any,
) -> tuple[str, dict[str, Any]]:
    props: dict[str, Any] = {
        "gate_name": gate_name,
        "gate_category": gate_category,
        "conclusion": conclusion,
        "source": source,
        **extra,
    }
    return GATE_COMPLETED, props


def pr_updated_event(
    *,
    action: str,
    pr_number: int | None = None,
    head_branch: str | None = None,
    pr_url: str | None = None,
    session_id: str | None = None,
    source: str = "github_webhook",
    **extra: Any,
) -> tuple[str, dict[str, Any]]:
    props: dict[str, Any] = {
        "action": action,
        "pr_number": pr_number,
        "head_branch": head_branch,
        "pr_url": pr_url,
        "session_id": session_id,
        "source": source,
        **extra,
    }
    return PR_UPDATED, props
