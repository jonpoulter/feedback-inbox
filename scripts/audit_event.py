#!/usr/bin/env python3
"""CLI to record human review and merge events in the Runlayer audit log."""

from __future__ import annotations

import argparse
import getpass
import subprocess
import sys

from audit.events import merge_event, review_event
from audit.runlayer_client import get_runlayer_client


def _git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _git_branch() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def cmd_record_review(args: argparse.Namespace) -> int:
    reviewer = args.reviewer or getpass.getuser()
    event_name, properties = review_event(
        reviewer=reviewer,
        ref=args.ref,
        decision=args.decision,
        session_id=args.session_id,
    )
    get_runlayer_client().emit_event(event_name, properties)
    print(f"Recorded review by {reviewer} on {args.ref} ({args.decision})")
    return 0


def cmd_record_merge(args: argparse.Namespace) -> int:
    merged_by = args.merged_by or getpass.getuser()
    ref = args.ref or _git_branch()
    sha = args.sha or _git_sha()
    event_name, properties = merge_event(
        merged_by=merged_by,
        ref=ref,
        sha=sha,
        session_id=args.session_id,
    )
    get_runlayer_client().emit_event(event_name, properties)
    print(f"Recorded merge of {ref} @ {sha[:8]} by {merged_by}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record Runlayer audit events for review/merge.")
    sub = parser.add_subparsers(dest="command", required=True)

    review = sub.add_parser("record-review", help="Record a code review event")
    review.add_argument("--reviewer", help="Reviewer name (default: current user)")
    review.add_argument("--ref", required=True, help="PR or branch reference")
    review.add_argument(
        "--decision",
        required=True,
        choices=["approved", "changes_requested", "commented"],
    )
    review.add_argument("--session-id", help="Cursor conversation_id to link the session")
    review.set_defaults(func=cmd_record_review)

    merge = sub.add_parser("record-merge", help="Record a merge event")
    merge.add_argument("--merged-by", help="Person who merged (default: current user)")
    merge.add_argument("--ref", help="Branch merged (default: current branch)")
    merge.add_argument("--sha", help="Commit SHA (default: HEAD)")
    merge.add_argument("--session-id", help="Cursor conversation_id to link the session")
    merge.set_defaults(func=cmd_record_merge)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
