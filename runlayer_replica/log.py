"""Append-only hash-chained audit log for the local Runlayer replica."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def compute_hash(prev_hash: str, event_body: dict[str, Any]) -> str:
    material = f"{prev_hash}:{_canonical_json(event_body)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class AuditLog:
    """Thread-safe append-only JSONL log with SHA-256 hash chain."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        self._read_error: str | None = None
        self._load_existing()

    def _load_existing(self) -> None:
        records, error = self._read_records_from_disk()
        self._set_chain_state(records)
        self._read_error = error

    def _set_chain_state(self, records: list[dict[str, Any]]) -> None:
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        for record in records:
            self._seq = int(record.get("seq", self._seq))
            self._prev_hash = str(record.get("hash", self._prev_hash))

    def _read_records_from_disk(self) -> tuple[list[dict[str, Any]], str | None]:
        if not self.path.is_file():
            return [], None

        records: list[dict[str, Any]] = []
        with self.path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    return records, f"line {line_number}: invalid JSON ({exc.msg})"
                if not isinstance(record, dict):
                    return records, f"line {line_number}: expected JSON object"
                records.append(record)
        ok, error = verify_chain(records)
        if not ok:
            return records, error
        return records, None

    def _refresh_state_from_disk(self) -> str | None:
        records, error = self._read_records_from_disk()
        if error is None:
            self._set_chain_state(records)
        self._read_error = error
        return error

    def _reset_if_log_missing(self) -> None:
        """Start a fresh chain when the log file has been deleted or emptied.

        Lets the demo be reset by simply removing (or truncating) the log file
        without restarting the server. Otherwise the stale in-memory seq and
        prev_hash would be written into a brand-new file, so the chain would no
        longer start at genesis and verification would immediately fail.
        """
        if self._seq == 0:
            return
        if not self.path.is_file() or self.path.stat().st_size == 0:
            self._seq = 0
            self._prev_hash = GENESIS_HASH
            self._read_error = None

    def append(self, event_type: str, event: dict[str, Any]) -> dict[str, Any]:
        received_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        event_body = {"event_type": event_type, "event": event}
        with self._lock:
            self._reset_if_log_missing()
            self._refresh_state_from_disk()
            if self._read_error:
                raise RuntimeError(f"audit log is corrupt: {self._read_error}")
            record_hash = compute_hash(self._prev_hash, event_body)
            self._seq += 1
            record = {
                "seq": self._seq,
                "received_at": received_at,
                "prev_hash": self._prev_hash,
                "hash": record_hash,
                "event_type": event_type,
                "event": event,
            }
            self._prev_hash = record_hash
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, separators=(",", ":")) + "\n")
        return record

    def read_all(self) -> list[dict[str, Any]]:
        records, _ = self.read_all_with_status()
        return records

    def read_all_with_status(self) -> tuple[list[dict[str, Any]], str | None]:
        with self._lock:
            records, error = self._read_records_from_disk()
            if error is None:
                self._set_chain_state(records)
            self._read_error = error
            return records, error


def verify_chain(records: list[dict[str, Any]]) -> tuple[bool, str | None]:
    """Recompute the hash chain; return (ok, first_error_message)."""
    prev = GENESIS_HASH
    for record in records:
        expected_prev = record.get("prev_hash")
        if expected_prev != prev:
            seq = record.get("seq", "?")
            return False, f"seq {seq}: prev_hash mismatch (expected {prev[:16]}…)"
        event_body = {
            "event_type": record.get("event_type"),
            "event": record.get("event"),
        }
        expected_hash = compute_hash(prev, event_body)
        actual_hash = record.get("hash")
        if actual_hash != expected_hash:
            seq = record.get("seq", "?")
            return False, f"seq {seq}: hash mismatch (tampered?)"
        prev = str(actual_hash)
    return True, None
