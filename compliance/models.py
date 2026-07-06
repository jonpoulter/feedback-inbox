"""Shared domain types for the compliance gate.

Kept in a neutral module so ``policy`` and ``scanner`` can both depend on
``Finding`` without importing each other (``scanner.pre_filter`` needs
``Policy``, so ``Finding`` cannot live in ``scanner``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal, Optional

Ecosystem = Literal["python", "npm"]
FindingKind = Literal["cve", "licence"]
Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"]
Reachability = Literal["reachable", "likely_reachable", "unclear", "not_reachable"]
Scope = Literal["prod", "dev", "test", "build"]
Confidence = Literal["high", "medium", "low"]


class Outcome(str, Enum):
    """Terminal verdict for a single finding."""

    PASS = "PASS"
    REVIEW = "REVIEW"
    FAIL = "FAIL"


@dataclass
class Finding:
    """One scanner candidate: a CVE or a licence obligation on a dependency."""

    id: str
    package: str
    ecosystem: Ecosystem
    kind: FindingKind
    version: Optional[str] = None
    # CVE fields
    severity: Optional[Severity] = None
    cvss: Optional[float] = None
    called: Optional[bool] = None
    # Licence fields
    license: Optional[str] = None
