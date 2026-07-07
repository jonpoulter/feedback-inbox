"""Map GitHub webhook payloads to Runlayer audit events.

Explicit field paths are documented in docs/features/2026-07-07-github-pr-audit-spec.md.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from audit.events import (
    GATE_COMPLETED,
    MERGE_COMPLETED,
    PR_UPDATED,
    REVIEW_COMPLETED,
    gate_event,
    merge_event,
    pr_updated_event,
    review_event,
)

_CONFIG_PATH = Path(__file__).resolve().parent / "github_gate_config.yaml"
_SESSION_MARKER = re.compile(r"<!--\s*cursor-session:([^>]+?)\s*-->")

SOURCE_GITHUB_WEBHOOK = "github_webhook"

# Dedup: (delivery_id, event_name, resource_id) → monotonic expiry
_DEDUP_TTL_SECONDS = 3600
_seen: dict[tuple[str, str, str], float] = {}


@dataclass
class GateConfig:
    gate_names_exact: dict[str, list[str]] = field(default_factory=dict)
    patterns: dict[str, list[str]] = field(default_factory=dict)
    reviewer_logins: dict[str, list[str]] = field(default_factory=dict)
    workflow_names: dict[str, list[str]] = field(default_factory=dict)
    _compiled_patterns: dict[str, list[re.Pattern[str]]] = field(
        default_factory=dict, repr=False
    )
    _compiled_reviewer: dict[str, list[re.Pattern[str]]] = field(
        default_factory=dict, repr=False
    )
    _compiled_workflows: dict[str, list[re.Pattern[str]]] = field(
        default_factory=dict, repr=False
    )

    @classmethod
    def load(cls, path: Path = _CONFIG_PATH) -> GateConfig:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        gate_names_exact: dict[str, list[str]] = {}
        for category, spec in (raw.get("gate_names") or {}).items():
            if isinstance(spec, dict) and "exact" in spec:
                gate_names_exact[category] = list(spec["exact"])
            elif isinstance(spec, list):
                gate_names_exact[category] = spec
        cfg = cls(
            gate_names_exact=gate_names_exact,
            patterns=raw.get("patterns", {}),
            reviewer_logins=raw.get("reviewer_logins", {}),
            workflow_names=raw.get("workflow_names", {}),
        )
        cfg._compile()
        return cfg

    def _compile(self) -> None:
        for category, pats in self.patterns.items():
            self._compiled_patterns[category] = [re.compile(p) for p in pats]
        for category, pats in self.reviewer_logins.items():
            self._compiled_reviewer[category] = [re.compile(p) for p in pats]
        for category, pats in self.workflow_names.items():
            self._compiled_workflows[category] = [re.compile(p) for p in pats]

    def classify_check(self, name: str, app_slug: str | None = None) -> str:
        for category, names in self.gate_names_exact.items():
            if name in names:
                return category
        haystack = name
        if app_slug:
            haystack = f"{name} {app_slug}"
        for category, compiled in self._compiled_patterns.items():
            if any(p.search(haystack) for p in compiled):
                return category
        return "other"

    def classify_reviewer(self, login: str) -> str | None:
        for category, compiled in self._compiled_reviewer.items():
            if any(p.search(login) for p in compiled):
                return category
        return None

    def is_automation_workflow(self, workflow_name: str) -> bool:
        for compiled in self._compiled_workflows.get("automation", []):
            if compiled.search(workflow_name):
                return True
        return False


def parse_session_id(pr_body: str | None) -> str | None:
    if not pr_body:
        return None
    match = _SESSION_MARKER.search(pr_body)
    return match.group(1).strip() if match else None


def _github_base(
    *,
    github_event: str,
    github_action: str,
    delivery_id: str | None,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "source": SOURCE_GITHUB_WEBHOOK,
        "github_event": github_event,
        "github_action": github_action,
    }
    if delivery_id:
        base["github_delivery_id"] = delivery_id
    return base


def _first_pull_request(check_run: dict[str, Any]) -> dict[str, Any] | None:
    prs = check_run.get("pull_requests")
    if isinstance(prs, list) and prs:
        first = prs[0]
        if isinstance(first, dict):
            return first
    return None


def _pr_fields(pull_request: dict[str, Any]) -> dict[str, Any]:
    head = pull_request.get("head") or {}
    body = pull_request.get("body")
    fields: dict[str, Any] = {}
    number = pull_request.get("number")
    if number is not None:
        fields["pr_number"] = number
    ref = head.get("ref")
    if ref:
        fields["head_branch"] = ref
    url = pull_request.get("html_url")
    if url:
        fields["pr_url"] = url
    session = parse_session_id(body if isinstance(body, str) else None)
    if session:
        fields["session_id"] = session
    return fields


def _check_actor_type(app_slug: str | None) -> str:
    if app_slug == "github-actions":
        return "github_actions"
    return "bot"


def _should_record(delivery_id: str | None, event_name: str, resource_id: str) -> bool:
    if not delivery_id:
        return True
    key = (delivery_id, event_name, resource_id)
    now = time.monotonic()
    expired = [k for k, exp in _seen.items() if exp <= now]
    for k in expired:
        del _seen[k]
    if key in _seen:
        return False
    _seen[key] = now + _DEDUP_TTL_SECONDS
    return True


def _map_check_run(
    action: str,
    payload: dict[str, Any],
    delivery_id: str | None,
    config: GateConfig,
) -> list[tuple[str, dict[str, Any]]]:
    if action != "completed":
        return []
    check_run = payload.get("check_run") or {}
    if check_run.get("status") != "completed":
        return []
    name = check_run.get("name") or ""
    app = check_run.get("app") or {}
    app_slug = app.get("slug")
    category = config.classify_check(name, app_slug)
    pr = _first_pull_request(check_run)
    pr_extra = _pr_fields(pr) if pr else {}
    if not pr_extra.get("head_branch"):
        suite = check_run.get("check_suite") or {}
        branch = suite.get("head_branch")
        if branch:
            pr_extra["head_branch"] = branch
    check_id = check_run.get("id")
    resource_id = f"check_run:{check_id}"
    if not _should_record(delivery_id, GATE_COMPLETED, resource_id):
        return []
    props = {
        **_github_base(
            github_event="check_run", github_action=action, delivery_id=delivery_id
        ),
        "gate_name": name,
        "gate_category": category,
        "conclusion": check_run.get("conclusion"),
        "actor": app_slug,
        "actor_type": _check_actor_type(app_slug),
        "check_run_id": check_id,
        **pr_extra,
    }
    return [gate_event(**{k: v for k, v in props.items() if k in _gate_keys()})]


def _gate_keys() -> set[str]:
    return {
        "gate_name",
        "gate_category",
        "conclusion",
        "actor",
        "actor_type",
        "pr_number",
        "head_branch",
        "pr_url",
        "session_id",
        "source",
        "github_event",
        "github_action",
        "github_delivery_id",
        "check_run_id",
        "workflow_run_id",
    }


def _map_pull_request_review(
    action: str,
    payload: dict[str, Any],
    delivery_id: str | None,
    config: GateConfig,
) -> list[tuple[str, dict[str, Any]]]:
    if action != "submitted":
        return []
    review = payload.get("review") or {}
    pull_request = payload.get("pull_request") or {}
    user = review.get("user") or {}
    login = user.get("login") or "unknown"
    user_type = user.get("type")
    actor_type = "human" if user_type == "User" else "bot"
    review_id = review.get("id")
    resource_id = f"review:{review_id}"
    if not _should_record(delivery_id, REVIEW_COMPLETED, resource_id):
        return []
    pr_extra = _pr_fields(pull_request)
    ref = pr_extra.get("head_branch") or str(pull_request.get("number", "unknown"))
    decision = review.get("state") or "commented"
    props: dict[str, Any] = {
        **_github_base(
            github_event="pull_request_review",
            github_action=action,
            delivery_id=delivery_id,
        ),
        "reviewer": login,
        "actor_type": actor_type,
        "decision": decision,
        "ref": ref,
        "review_id": review_id,
        **pr_extra,
    }
    bot_category = config.classify_reviewer(login)
    if bot_category:
        props["gate_category"] = bot_category
    skip = ("reviewer", "ref", "decision", "session_id")
    extras = {k: v for k, v in props.items() if k not in skip}
    return [
        review_event(
            reviewer=props["reviewer"],
            ref=props["ref"],
            decision=props["decision"],
            session_id=props.get("session_id"),
            **extras,
        )
    ]


def _map_pull_request(
    action: str,
    payload: dict[str, Any],
    delivery_id: str | None,
) -> list[tuple[str, dict[str, Any]]]:
    pull_request = payload.get("pull_request") or {}
    pr_extra = _pr_fields(pull_request)
    number = pull_request.get("number", "unknown")

    if action in ("opened", "synchronize"):
        resource_id = f"pr:{number}:{action}"
        if not _should_record(delivery_id, PR_UPDATED, resource_id):
            return []
        props = {
            **_github_base(
                github_event="pull_request", github_action=action, delivery_id=delivery_id
            ),
            "action": action,
            **pr_extra,
        }
        return [pr_updated_event(**_pr_updated_kwargs(props))]

    if action == "closed" and pull_request.get("merged") is True:
        resource_id = f"pr:{number}:merged"
        if not _should_record(delivery_id, MERGE_COMPLETED, resource_id):
            return []
        sender = payload.get("sender") or {}
        props = {
            **_github_base(
                github_event="pull_request", github_action=action, delivery_id=delivery_id
            ),
            "merged_by": sender.get("login") or "unknown",
            "ref": pr_extra.get("head_branch") or str(number),
            "sha": pull_request.get("merge_commit_sha") or "unknown",
            **pr_extra,
        }
        return [
            merge_event(
                merged_by=props["merged_by"],
                ref=props["ref"],
                sha=props["sha"],
                session_id=props.get("session_id"),
                **{
                    k: v
                    for k, v in props.items()
                    if k not in ("merged_by", "ref", "sha", "session_id")
                },
            )
        ]

    return []


def _pr_updated_kwargs(props: dict[str, Any]) -> dict[str, Any]:
    return {
        "action": props["action"],
        "pr_number": props.get("pr_number"),
        "head_branch": props.get("head_branch"),
        "pr_url": props.get("pr_url"),
        "session_id": props.get("session_id"),
        "source": props.get("source"),
        "github_event": props.get("github_event"),
        "github_action": props.get("github_action"),
        "github_delivery_id": props.get("github_delivery_id"),
    }


def _map_workflow_run(
    action: str,
    payload: dict[str, Any],
    delivery_id: str | None,
    config: GateConfig,
) -> list[tuple[str, dict[str, Any]]]:
    if action != "completed":
        return []
    workflow_run = payload.get("workflow_run") or {}
    name = workflow_run.get("name") or ""
    if not config.is_automation_workflow(name):
        return []
    run_id = workflow_run.get("id")
    resource_id = f"workflow_run:{run_id}"
    if not _should_record(delivery_id, GATE_COMPLETED, resource_id):
        return []
    actor = workflow_run.get("actor") or {}
    actor_login = actor.get("login")
    actor_type_raw = actor.get("type")
    actor_type = "human" if actor_type_raw == "User" else "bot"
    prs = workflow_run.get("pull_requests")
    pr_extra: dict[str, Any] = {}
    if isinstance(prs, list) and prs and isinstance(prs[0], dict):
        pr_extra = _pr_fields(prs[0])
    if not pr_extra.get("head_branch"):
        branch = workflow_run.get("head_branch")
        if branch:
            pr_extra["head_branch"] = branch
    props = {
        **_github_base(
            github_event="workflow_run", github_action=action, delivery_id=delivery_id
        ),
        "gate_name": name,
        "gate_category": "automation",
        "conclusion": workflow_run.get("conclusion"),
        "actor": actor_login,
        "actor_type": actor_type,
        "workflow_run_id": run_id,
        **pr_extra,
    }
    return [gate_event(**{k: v for k, v in props.items() if k in _gate_keys()})]


def map_github_webhook(
    github_event: str,
    payload: dict[str, Any],
    *,
    delivery_id: str | None = None,
    config: GateConfig | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Map a GitHub webhook to zero or more (event_name, properties) pairs."""
    cfg = config or GateConfig.load()
    action = str(payload.get("action") or "")

    if github_event == "check_run":
        return _map_check_run(action, payload, delivery_id, cfg)
    if github_event == "pull_request_review":
        return _map_pull_request_review(action, payload, delivery_id, cfg)
    if github_event == "pull_request":
        return _map_pull_request(action, payload, delivery_id)
    if github_event == "workflow_run":
        return _map_workflow_run(action, payload, delivery_id, cfg)
    return []


def reset_dedup_cache() -> None:
    """Clear dedup state (for tests)."""
    _seen.clear()
