"""FastAPI server: Runlayer SDK-compatible ingest + audit log viewer."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from audit.github_events import map_github_webhook
from audit.github_webhook import verify_github_signature
from runlayer_replica.log import AuditLog

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = Path(os.environ.get("AUDIT_LOG_PATH", ROOT / "audit-log.jsonl"))
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Endpoints the viewer polls every ~2s; drop them from the uvicorn access log
# so it isn't flooded, without disabling access logging for real traffic.
POLLING_PATHS = ("/audit-log.jsonl", "/api/health", "/api/verify-chain")


class SuppressPollingAccessLog(logging.Filter):
    """Filter out uvicorn access-log records for the viewer polling endpoints."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            request_target = str(args[2]).split("?", 1)[0]
            if request_target in POLLING_PATHS:
                return False
        return True


logging.getLogger("uvicorn.access").addFilter(SuppressPollingAccessLog())

app = FastAPI(title="Runlayer Local Replica", version="0.1.0")
audit_log = AuditLog(LOG_PATH)


def _record_ingest(event_type: str, body: dict[str, Any]) -> JSONResponse:
    record = audit_log.append(event_type, body)
    return JSONResponse({"status": "recorded", "seq": record["seq"]})


@app.post("/api/v1/hooks/events")
async def ingest_event(request: Request) -> JSONResponse:
    body = await request.json()
    return _record_ingest("hook_event", body)


@app.post("/api/v1/webhooks/github")
async def github_webhook(request: Request) -> JSONResponse:
    """Ingest GitHub webhooks (relayed via Smee) into the audit log.

    Verifies the HMAC signature when GITHUB_WEBHOOK_SECRET is set, maps the
    payload to zero or more audit events, and appends each to the log. Always
    returns 200 for accepted deliveries (even when nothing maps) so GitHub does
    not retry benign events.
    """
    raw_body = await request.body()
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET") or None
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_github_signature(raw_body, signature, secret):
        return JSONResponse({"error": "invalid signature"}, status_code=401)

    github_event = request.headers.get("X-GitHub-Event", "")
    delivery_id = request.headers.get("X-GitHub-Delivery")

    try:
        payload = json.loads(raw_body) if raw_body else {}
    except json.JSONDecodeError:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error": "invalid payload"}, status_code=400)

    mapped = map_github_webhook(github_event, payload, delivery_id=delivery_id)
    seqs: list[int] = []
    for event_name, properties in mapped:
        record = audit_log.append(
            "hook_event", {"event_name": event_name, "payload": properties}
        )
        seqs.append(record["seq"])

    return JSONResponse({"status": "recorded", "recorded": len(seqs), "seqs": seqs})


@app.post("/api/v1/hooks/tool/pre")
async def tool_pre(request: Request) -> JSONResponse:
    body = await request.json()
    audit_log.append("tool_pre", body)
    return JSONResponse({"permission": "allow"})


@app.post("/api/v1/hooks/tool/post")
async def tool_post(request: Request) -> JSONResponse:
    body = await request.json()
    audit_log.append("tool_post", body)
    return JSONResponse({})


@app.get("/")
async def viewer() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/audit-log.jsonl")
async def raw_log() -> PlainTextResponse:
    if not LOG_PATH.is_file():
        return PlainTextResponse("")
    return PlainTextResponse(LOG_PATH.read_text(encoding="utf-8"), media_type="text/plain")


@app.get("/api/health")
async def health() -> JSONResponse:
    records, error = audit_log.read_all_with_status()
    body: dict[str, Any] = {
        "status": "corrupt" if error else "ok",
        "entries": len(records),
    }
    if error:
        body["message"] = error
    return JSONResponse(body)


@app.get("/api/verify-chain")
async def verify_chain_endpoint() -> JSONResponse:
    from runlayer_replica.log import verify_chain

    records, error = audit_log.read_all_with_status()
    if error:
        return JSONResponse({"ok": False, "message": error, "entries": len(records)})
    ok, message = verify_chain(records)
    return JSONResponse({"ok": ok, "message": message, "entries": len(records)})
