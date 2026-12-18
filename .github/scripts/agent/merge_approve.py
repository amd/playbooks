# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Final approver: one more independent agent looks at a PR that passed every
deterministic gate, the security check and the review, and decides merge or hold.

Runs on the internal runner with the gateway key and no GitHub token. It sees
the diff, the earlier agents' comment and the PR text, all as data.

    merge_approve.py --pr .merge-in/<n>/pr.json --out decision.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import model_for  # noqa: E402
from llm import UNTRUSTED, NotConfigured, ask_json, fence, prompt  # noqa: E402


def validate(v: dict) -> None:
    if v.get("decision") not in ("merge", "hold"):
        raise ValueError("decision must be merge or hold")
    if not v.get("reason"):
        raise ValueError("reason is required")


def build_data(pr: dict) -> str:
    meta = {k: pr[k] for k in ("number", "title", "body", "author", "is_agent_pr", "diff_truncated")}
    return (UNTRUSTED + fence("PR_METADATA", meta) + "\n\n" + fence("EARLIER_AGENT_CHECKS", pr["checks_comment"])
            + "\n\n" + fence("DIFF", pr["diff"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    pr = json.loads(args.pr.read_text(encoding="utf-8"))
    model = ""
    data = build_data(pr)
    if pr["diff_truncated"]:
        v = {"decision": "hold", "reason": "The diff is too large for the final approver to read in full.",
             "model": "(none: deterministic)"}
    else:
        try:
            model = model_for("approver")
            v = ask_json(model, prompt("approve-prompt.md"), data, validate, 3000)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            v = {"decision": "error", "reason": f"{type(exc).__name__}: {str(exc)[:300]}",
                 "model": model or "(not configured)",
                 "config_error": not model or isinstance(exc, (FileNotFoundError, NotConfigured))}
    v.update({"pr": pr["number"], "head_sha": pr["head_sha"]})
    args.out.write_text(json.dumps(v, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"#{pr['number']}: {v['decision']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
