#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
"""Seal a fix-agent result that may concern a security problem.

Workflow artifacts in a public repository can be downloaded by any signed-in user, so
when the agent flagged the issue as a security report, or the issue text reads like
one, the patch, the agent's outcome and the issue check are replaced before upload.
publish.py then posts only the pointer to the security policy (or, for a maintainer
who asked with agent-fix, says the attempt was withheld).

    seal.py <result dir>       exit 0 always; prints "sealed" when it sealed
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import reads_like_security  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1])
    try:
        outcome = json.loads((out / "outcome.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        outcome = {}
    issue = json.loads((out / "issue.json").read_text(encoding="utf-8"))
    flagged = isinstance(outcome, dict) and outcome.get("security_report") is True
    if not (flagged or reads_like_security(issue)):
        return 0
    (out / "patch.diff").write_text("", encoding="utf-8")
    (out / "issue-check.json").unlink(missing_ok=True)
    (out / "outcome.json").write_text(json.dumps({
        "outcome": "decline", "security_report": flagged, "sealed": True,
        "reason": "Withheld: the issue may describe a security problem."}), encoding="utf-8")
    print("sealed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
