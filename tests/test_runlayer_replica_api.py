"""Integration tests for Runlayer replica ingest API."""

import hashlib
import hmac
import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from audit.github_events import reset_dedup_cache
from runlayer_replica import server as replica_server
from runlayer_replica.log import AuditLog


def _access_record(request_target: str) -> logging.LogRecord:
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:1", "GET", request_target, "1.1", 200),
        exc_info=None,
    )
    return record


def test_polling_access_log_suppressed():
    log_filter = replica_server.SuppressPollingAccessLog()
    assert log_filter.filter(_access_record("/audit-log.jsonl?123")) is False
    assert log_filter.filter(_access_record("/api/health")) is False


def test_real_traffic_access_log_kept():
    log_filter = replica_server.SuppressPollingAccessLog()
    assert log_filter.filter(_access_record("/api/v1/hooks/events")) is True
    assert log_filter.filter(_access_record("/")) is True


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    log_path = tmp_path / "audit-log.jsonl"
    monkeypatch.setattr(replica_server, "LOG_PATH", log_path)
    monkeypatch.setattr(replica_server, "audit_log", AuditLog(log_path))
    return TestClient(replica_server.app)


def test_ingest_event(client: TestClient):
    body = {
        "client": "python-sdk",
        "event_name": "dev.work.intended",
        "payload": {"session_id": "conv-1", "prompt": "test"},
    }
    response = client.post("/api/v1/hooks/events", json=body)
    assert response.status_code == 200
    assert response.json()["status"] == "recorded"
    assert response.json()["seq"] == 1


def test_tool_pre_allows(client: TestClient):
    response = client.post(
        "/api/v1/hooks/tool/pre",
        json={"tool_name": "Shell", "session_id": "s1"},
    )
    assert response.status_code == 200
    assert response.json()["permission"] == "allow"


def test_raw_log_endpoint(client: TestClient):
    client.post(
        "/api/v1/hooks/events",
        json={"event_name": "dev.merge.completed", "payload": {"ref": "main"}},
    )
    response = client.get("/audit-log.jsonl")
    assert response.status_code == 200
    lines = [json.loads(line) for line in response.text.strip().split("\n")]
    assert len(lines) == 1
    assert lines[0]["event"]["event_name"] == "dev.merge.completed"


def test_health_and_verify_report_corrupt_log_without_500(client: TestClient):
    client.post(
        "/api/v1/hooks/events",
        json={"event_name": "dev.work.intended", "payload": {"session_id": "s1"}},
    )
    replica_server.LOG_PATH.write_text(
        replica_server.LOG_PATH.read_text(encoding="utf-8") + '{"truncated":',
        encoding="utf-8",
    )

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "corrupt"
    assert "line 2: invalid JSON" in health.json()["message"]

    verify = client.get("/api/verify-chain")
    assert verify.status_code == 200
    assert verify.json()["ok"] is False
    assert "line 2: invalid JSON" in verify.json()["message"]


def test_sdk_emit_event_against_replica(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Real runlayer-hooks-sdk publishes to the local replica.

    Requires the optional ``audit`` extra (``runlayer-hooks-sdk``); skipped when
    that dependency is not installed (e.g. CI installs only ``[dev,compliance]``).
    """
    RunlayerClient = pytest.importorskip("runlayer_sdk").RunlayerClient

    log_path = tmp_path / "audit-log.jsonl"
    monkeypatch.setattr(replica_server, "LOG_PATH", log_path)
    monkeypatch.setattr(replica_server, "audit_log", AuditLog(log_path))

    tc = TestClient(replica_server.app)

    def fetch_impl(url: str, opts: dict) -> object:
        path = url.replace("http://testserver", "")
        response = tc.post(
            path,
            content=opts["body"],
            headers=opts.get("headers", {}),
        )

        class _Resp:
            is_success = response.status_code < 400
            status_code = response.status_code
            text = response.text

            def json(self) -> dict:
                return response.json()

        return _Resp()

    rl = RunlayerClient(
        base_url="http://testserver",
        api_key="rl_local_demo",
        allow_insecure_transport=True,
        fetch_impl=fetch_impl,
        client_version="test/0.1",
    )
    rl.emit_event(
        "dev.work.intended",
        {"session_id": "sdk-test", "prompt": "hello"},
        strict=True,
    )

    records = AuditLog(log_path).read_all()
    assert len(records) == 1
    assert records[0]["event"]["event_name"] == "dev.work.intended"


def _check_run_body(name: str = "Backend tests") -> bytes:
    payload = {
        "action": "completed",
        "check_run": {
            "id": 123,
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "app": {"slug": "github-actions"},
            "pull_requests": [
                {
                    "number": 7,
                    "html_url": "https://github.com/org/repo/pull/7",
                    "head": {"ref": "feature/x"},
                    "body": "body\n<!-- cursor-session:conv-1 -->",
                }
            ],
        },
    }
    return json.dumps(payload).encode("utf-8")


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.fixture(autouse=True)
def _clear_dedup():
    reset_dedup_cache()
    yield
    reset_dedup_cache()


def test_github_webhook_unsigned_when_no_secret(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    body = _check_run_body()
    response = client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": "check_run",
            "X-GitHub-Delivery": "d-1",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 200
    assert response.json()["recorded"] == 1


def test_github_webhook_valid_signature(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s3cret")
    body = _check_run_body()
    response = client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": "check_run",
            "X-GitHub-Delivery": "d-2",
            "X-Hub-Signature-256": _sign("s3cret", body),
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 200
    assert response.json()["recorded"] == 1


def test_github_webhook_invalid_signature_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s3cret")
    body = _check_run_body()
    response = client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": "check_run",
            "X-GitHub-Delivery": "d-3",
            "X-Hub-Signature-256": "sha256=deadbeef",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 401


def test_github_webhook_unmapped_event_no_records(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    response = client.post(
        "/api/v1/webhooks/github",
        content=json.dumps({"zen": "ping"}).encode(),
        headers={
            "X-GitHub-Event": "ping",
            "X-GitHub-Delivery": "d-4",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 200
    assert response.json()["recorded"] == 0


def test_github_webhook_records_mapped_event_in_log(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    body = _check_run_body("Dependency compliance gate (advisory)")
    client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": "check_run",
            "X-GitHub-Delivery": "d-5",
            "Content-Type": "application/json",
        },
    )
    log = client.get("/audit-log.jsonl").text
    lines = [json.loads(line) for line in log.strip().split("\n")]
    assert lines[-1]["event"]["event_name"] == "dev.gate.completed"
    assert lines[-1]["event"]["payload"]["gate_category"] == "compliance"
    assert lines[-1]["event"]["payload"]["source"] == "github_webhook"
