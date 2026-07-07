"""Runlayer SDK client wrapper with fail-open behaviour for Cursor hooks."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

_CLIENT_VERSION = "feedback-inbox-hooks/0.1.0"
_LOCAL_DEMO_API_KEY = "rl_local_demo"


def _load_dotenv() -> None:
    """Load repo-root .env when present (optional for hooks)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    root = Path(__file__).resolve().parents[1]
    env_path = root / ".env"
    if env_path.is_file():
        load_dotenv(env_path)


class _NoOpRunlayerClient:
    """Fail-open sink when Runlayer is not configured."""

    client_name = "noop"

    def emit_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        transcript: str | None = None,
        *,
        strict: bool = False,
    ) -> None:
        del event_name, payload, transcript, strict


def _ensure_local_demo_env() -> None:
    """Default local replica settings when unset (demo convenience)."""
    if not os.environ.get("RUNLAYER_BASE_URL"):
        os.environ["RUNLAYER_BASE_URL"] = "http://localhost:8787"
    if not os.environ.get("RUNLAYER_API_KEY"):
        os.environ["RUNLAYER_API_KEY"] = _LOCAL_DEMO_API_KEY
    if os.environ.get("RUNLAYER_ALLOW_INSECURE_TRANSPORT") is None:
        os.environ["RUNLAYER_ALLOW_INSECURE_TRANSPORT"] = "1"
    os.environ.setdefault("RUNLAYER_HOOK_ENFORCEMENT_FAILURE_MODE", "open")


@lru_cache(maxsize=1)
def get_runlayer_client() -> Any:
    """Return a RunlayerClient singleton, or a no-op client when unconfigured."""
    _load_dotenv()
    base_url = os.environ.get("RUNLAYER_BASE_URL")
    api_key = os.environ.get("RUNLAYER_API_KEY")
    agent_id = os.environ.get("RUNLAYER_AGENT_CLIENT_ID")
    if not base_url and not api_key and not agent_id:
        return _NoOpRunlayerClient()

    _ensure_local_demo_env()
    try:
        from runlayer_sdk import RunlayerClient

        return RunlayerClient.from_env(
            client_version=_CLIENT_VERSION,
            enforcement_failure_mode="open",
        )
    except Exception:
        return _NoOpRunlayerClient()
