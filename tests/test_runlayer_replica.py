"""Tests for append-only hash-chained audit log."""

import json
from pathlib import Path

import pytest

from runlayer_replica.log import GENESIS_HASH, AuditLog, compute_hash, verify_chain


def test_append_creates_hash_chain(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    first = log.append("hook_event", {"event_name": "dev.work.intended", "payload": {"x": 1}})
    second = log.append("hook_event", {"event_name": "dev.tool.used", "payload": {"y": 2}})

    assert first["seq"] == 1
    assert first["prev_hash"] == GENESIS_HASH
    assert second["seq"] == 2
    assert second["prev_hash"] == first["hash"]

    records = log.read_all()
    ok, err = verify_chain(records)
    assert ok, err


def test_verify_detects_tamper(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"event_name": "a"})

    records = log.read_all()
    records[0]["event"]["event_name"] = "tampered"
    ok, err = verify_chain(records)
    assert not ok
    assert err is not None


def test_reload_preserves_chain(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log1 = AuditLog(log_path)
    log1.append("hook_event", {"n": 1})
    log2 = AuditLog(log_path)
    third = log2.append("hook_event", {"n": 2})
    assert third["seq"] == 2
    assert len(log2.read_all()) == 2


def test_reload_with_corrupt_tail_reports_error_without_crashing(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"n": 1})
    log_path.write_text(
        log_path.read_text(encoding="utf-8") + '{"truncated":',
        encoding="utf-8",
    )

    reloaded = AuditLog(log_path)
    records, error = reloaded.read_all_with_status()

    assert len(records) == 1
    assert error is not None
    assert "line 2: invalid JSON" in error


def test_append_recovers_after_corrupt_log_is_repaired(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"n": 1})
    valid_log = log_path.read_text(encoding="utf-8")
    log_path.write_text(valid_log + '{"truncated":', encoding="utf-8")

    records, error = log.read_all_with_status()
    assert len(records) == 1
    assert error is not None

    log_path.write_text(valid_log, encoding="utf-8")
    repaired = log.append("hook_event", {"n": 2})

    assert repaired["seq"] == 2
    records = log.read_all()
    ok, err = verify_chain(records)
    assert ok, err


def test_append_rejects_unnoticed_corrupt_tail(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"n": 1})
    valid_log = log_path.read_text(encoding="utf-8")
    log_path.write_text(valid_log + '{"truncated":', encoding="utf-8")

    with pytest.raises(RuntimeError, match="audit log is corrupt: line 2: invalid JSON"):
        log.append("hook_event", {"n": 2})

    assert log_path.read_text(encoding="utf-8") == valid_log + '{"truncated":'


def test_append_rejects_unnoticed_hash_mismatch(tmp_path: Path):
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"n": 1})
    tampered = log.read_all()[0]
    tampered["event"]["n"] = 999
    tampered_log = json.dumps(tampered, separators=(",", ":")) + "\n"
    log_path.write_text(tampered_log, encoding="utf-8")

    with pytest.raises(RuntimeError, match="audit log is corrupt: seq 1: hash mismatch"):
        log.append("hook_event", {"n": 2})

    assert log_path.read_text(encoding="utf-8") == tampered_log
    assert log.read_all_with_status()[1] == "seq 1: hash mismatch (tampered?)"


def test_delete_log_resets_chain(tmp_path: Path):
    """Deleting the log mid-session starts a clean chain from genesis."""
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"n": 1})
    log.append("hook_event", {"n": 2})

    log_path.unlink()

    fresh = log.append("hook_event", {"n": 3})
    assert fresh["seq"] == 1
    assert fresh["prev_hash"] == GENESIS_HASH

    records = log.read_all()
    assert len(records) == 1
    ok, err = verify_chain(records)
    assert ok, err


def test_empty_log_resets_chain(tmp_path: Path):
    """Truncating the log to empty also starts a clean chain."""
    log_path = tmp_path / "audit-log.jsonl"
    log = AuditLog(log_path)
    log.append("hook_event", {"n": 1})

    log_path.write_text("", encoding="utf-8")

    fresh = log.append("hook_event", {"n": 2})
    assert fresh["seq"] == 1
    assert fresh["prev_hash"] == GENESIS_HASH


def test_compute_hash_is_deterministic():
    body = {"event_type": "hook_event", "event": {"a": 1}}
    h1 = compute_hash(GENESIS_HASH, body)
    h2 = compute_hash(GENESIS_HASH, body)
    assert h1 == h2
