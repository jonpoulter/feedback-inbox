"""Cursor hook entrypoint: read stdin JSON, emit a Runlayer audit event, exit 0.

Does not write the hook response to stdout; the wrapper (runlayer-audit.sh) is the
single source of the `{}` JSON object Cursor expects, so this stays silent on stdout.
"""

from __future__ import annotations

import json
import sys

from audit.events import map_hook_payload
from audit.runlayer_client import get_runlayer_client


def main() -> None:
    hook_event = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.read()
    payload: dict = {}
    if raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {"raw": raw[:2000]}

    mapped = map_hook_payload(hook_event, payload)
    if mapped is not None:
        event_name, properties = mapped
        client = get_runlayer_client()
        client.emit_event(event_name, properties)

    sys.exit(0)


if __name__ == "__main__":
    main()
