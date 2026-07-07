"""GitHub webhook signature verification."""

from __future__ import annotations

import hashlib
import hmac


def verify_github_signature(
    body: bytes,
    signature_header: str | None,
    secret: str | None,
) -> bool:
    """Validate X-Hub-Signature-256 when a secret is configured."""
    if not secret:
        return True
    if not signature_header:
        return False
    prefix = "sha256="
    if not signature_header.startswith(prefix):
        return False
    received = signature_header[len(prefix) :]
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(received, expected)
