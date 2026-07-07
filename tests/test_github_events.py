"""Tests for GitHub webhook → audit event mapping."""

from audit.events import (
    GATE_COMPLETED,
    MERGE_COMPLETED,
    PR_UPDATED,
    REVIEW_COMPLETED,
    SOURCE_MANUAL_CLI,
)
from audit.github_events import (
    SOURCE_GITHUB_WEBHOOK,
    map_github_webhook,
    parse_session_id,
    reset_dedup_cache,
)

PR_BODY = "Fix filter colors\n\n<!-- cursor-session:conv-abc-123 -->"


def _check_run_payload(name: str, conclusion: str = "success", **overrides):
    base = {
        "action": "completed",
        "check_run": {
            "id": 9001,
            "name": name,
            "status": "completed",
            "conclusion": conclusion,
            "app": {"slug": "github-actions"},
            "pull_requests": [
                {
                    "number": 42,
                    "html_url": "https://github.com/org/repo/pull/42",
                    "head": {"ref": "feature/filter-blue"},
                    "body": PR_BODY,
                }
            ],
        },
    }
    base["check_run"].update(overrides.get("check_run", {}))
    return base


def setup_function():
    reset_dedup_cache()


def test_parse_session_id():
    assert parse_session_id(PR_BODY) == "conv-abc-123"
    assert parse_session_id("no marker") is None


def test_check_run_backend_ci():
    events = map_github_webhook(
        "check_run",
        _check_run_payload("Backend tests"),
        delivery_id="del-1",
    )
    assert len(events) == 1
    name, props = events[0]
    assert name == GATE_COMPLETED
    assert props["gate_name"] == "Backend tests"
    assert props["gate_category"] == "ci"
    assert props["conclusion"] == "success"
    assert props["actor"] == "github-actions"
    assert props["actor_type"] == "github_actions"
    assert props["source"] == SOURCE_GITHUB_WEBHOOK
    assert props["pr_number"] == 42
    assert props["head_branch"] == "feature/filter-blue"
    assert props["session_id"] == "conv-abc-123"


def test_check_run_frontend_ci():
    _, props = map_github_webhook(
        "check_run", _check_run_payload("Frontend tests"), delivery_id="del-2"
    )[0]
    assert props["gate_category"] == "ci"


def test_check_run_compliance_gate():
    _, props = map_github_webhook(
        "check_run",
        _check_run_payload("Dependency compliance gate (advisory)"),
        delivery_id="del-3",
    )[0]
    assert props["gate_category"] == "compliance"


def test_check_run_security_agent():
    _, props = map_github_webhook(
        "check_run",
        _check_run_payload("Cursor Security Agent"),
        delivery_id="del-4",
    )[0]
    assert props["gate_category"] == "security"
    assert props["actor_type"] == "github_actions"


def test_check_run_bugbot_check():
    payload = _check_run_payload("BugBot")
    payload["check_run"]["app"] = {"slug": "cursor"}
    _, props = map_github_webhook("check_run", payload, delivery_id="del-5")[0]
    assert props["gate_category"] == "bugbot"
    assert props["actor"] == "cursor"
    assert props["actor_type"] == "bot"


def test_check_run_ignores_in_progress():
    payload = _check_run_payload("Backend tests")
    payload["check_run"]["status"] = "in_progress"
    assert map_github_webhook("check_run", payload, delivery_id="del-6") == []


def test_human_review_submitted():
    payload = {
        "action": "submitted",
        "review": {
            "id": 7001,
            "user": {"login": "alice", "type": "User"},
            "state": "approved",
        },
        "pull_request": {
            "number": 42,
            "html_url": "https://github.com/org/repo/pull/42",
            "head": {"ref": "feature/filter-blue"},
            "body": PR_BODY,
        },
    }
    events = map_github_webhook(
        "pull_request_review", payload, delivery_id="del-7"
    )
    assert len(events) == 1
    name, props = events[0]
    assert name == REVIEW_COMPLETED
    assert props["reviewer"] == "alice"
    assert props["actor_type"] == "human"
    assert props["decision"] == "approved"
    assert props["source"] == SOURCE_GITHUB_WEBHOOK
    assert props.get("gate_category") is None
    assert props["session_id"] == "conv-abc-123"


def test_bugbot_review_submitted():
    payload = {
        "action": "submitted",
        "review": {
            "id": 7002,
            "user": {"login": "cursor[bot]", "type": "Bot"},
            "state": "commented",
        },
        "pull_request": {
            "number": 42,
            "head": {"ref": "feature/filter-blue"},
            "html_url": "https://github.com/org/repo/pull/42",
            "body": PR_BODY,
        },
    }
    _, props = map_github_webhook(
        "pull_request_review", payload, delivery_id="del-8"
    )[0]
    assert props["actor_type"] == "bot"
    assert props["gate_category"] == "bugbot"


def test_pr_opened():
    payload = {
        "action": "opened",
        "pull_request": {
            "number": 42,
            "html_url": "https://github.com/org/repo/pull/42",
            "head": {"ref": "feature/filter-blue"},
            "body": PR_BODY,
        },
    }
    name, props = map_github_webhook("pull_request", payload, delivery_id="del-9")[0]
    assert name == PR_UPDATED
    assert props["action"] == "opened"
    assert props["pr_number"] == 42


def test_pr_merged():
    payload = {
        "action": "closed",
        "sender": {"login": "alice"},
        "pull_request": {
            "number": 42,
            "merged": True,
            "merge_commit_sha": "abc123def456",
            "html_url": "https://github.com/org/repo/pull/42",
            "head": {"ref": "feature/filter-blue"},
            "body": PR_BODY,
        },
    }
    name, props = map_github_webhook("pull_request", payload, delivery_id="del-10")[0]
    assert name == MERGE_COMPLETED
    assert props["merged_by"] == "alice"
    assert props["sha"] == "abc123def456"
    assert props["source"] == SOURCE_GITHUB_WEBHOOK


def test_pr_closed_unmerged_ignored():
    payload = {
        "action": "closed",
        "pull_request": {"number": 42, "merged": False, "head": {"ref": "feature/x"}},
    }
    assert map_github_webhook("pull_request", payload, delivery_id="del-11") == []


def test_workflow_run_automation_on_main():
    payload = {
        "action": "completed",
        "workflow_run": {
            "id": 5001,
            "name": "find critical bugs",
            "conclusion": "success",
            "head_branch": "main",
            "event": "push",
            "actor": {"login": "github-actions[bot]", "type": "Bot"},
        },
    }
    name, props = map_github_webhook("workflow_run", payload, delivery_id="del-12")[0]
    assert name == GATE_COMPLETED
    assert props["gate_category"] == "automation"
    assert props["gate_name"] == "find critical bugs"
    assert props["head_branch"] == "main"


def test_workflow_run_ci_ignored():
    payload = {
        "action": "completed",
        "workflow_run": {
            "id": 5002,
            "name": "CI",
            "conclusion": "success",
            "head_branch": "feature/filter-blue",
        },
    }
    assert map_github_webhook("workflow_run", payload, delivery_id="del-13") == []


def test_dedup_same_delivery():
    payload = _check_run_payload("Backend tests")
    first = map_github_webhook("check_run", payload, delivery_id="del-dup")
    second = map_github_webhook("check_run", payload, delivery_id="del-dup")
    assert len(first) == 1
    assert second == []


def test_manual_cli_source_default():
    from audit.events import merge_event, review_event

    _, review = review_event(reviewer="a", ref="b", decision="approved")
    assert review["source"] == SOURCE_MANUAL_CLI
    _, merge = merge_event(merged_by="a", ref="b", sha="c")
    assert merge["source"] == SOURCE_MANUAL_CLI
