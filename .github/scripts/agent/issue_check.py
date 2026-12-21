# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Independent second opinion on what the fix agent decided for one issue.

Runs in the fix job (it needs the gateway key) on a model from a different
family than the fix agent. For a decline or a request for information it says
whether it agrees; publish.py posts the result and, on disagreement, hands the
issue to a maintainer instead of leaving it declined. A fix gets its independent
checks on the PR (security check, review, final approver).

    issue_check.py --issue .agent-in/issue.json --outcome .agent-out/outcome.json --out issue-check.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import model_for, reads_like_security  # noqa: E402
from llm import UNTRUSTED, NotConfigured, ask_json, fence, system  # noqa: E402


def validate(v: dict) -> None:
    if not isinstance(v.get("agree"), bool):
        raise ValueError("agree must be true or false")
    if not v.get("assessment"):
        raise ValueError("assessment is required")


def build_data(issue: dict, outcome: dict) -> str:
    return UNTRUSTED + fence("ISSUE", issue) + "\n\n" + fence("FIX_AGENT_OUTCOME", outcome)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=Path, required=True)
    ap.add_argument("--outcome", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    issue = json.loads(args.issue.read_text(encoding="utf-8"))
    try:
        outcome = json.loads(args.outcome.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        outcome = {"outcome": "none", "summary": "the fix agent produced no outcome"}
    if outcome.get("security_report") is True or reads_like_security(issue):
        args.out.write_text(json.dumps({"skipped": "possible security report"}), encoding="utf-8")
        return 0
    if outcome.get("outcome") == "fix":
        args.out.write_text(json.dumps({"skipped": "fix outcomes are checked on the PR"}), encoding="utf-8")
        return 0
    model = ""
    try:
        # Inside the try: an unset model variable or a missing skill becomes an error verdict, not a crash.
        model = model_for("issue")
        v = ask_json(model, system("issue-check-prompt.md", "issue-response"), build_data(issue, outcome), validate, 3000)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        v = {"error": f"{type(exc).__name__}: {str(exc)[:300]}", "model": model or "(not configured)",
             "config_error": not model or isinstance(exc, (FileNotFoundError, NotConfigured))}
    args.out.write_text(json.dumps(v, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v.get(k) for k in ("agree", "recommended", "error", "model")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
