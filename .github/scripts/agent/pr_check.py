# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Run the two independent checker agents on one PR: a security check and a review.

Runs on the internal runner with the gateway key and no GitHub token. Each agent
is a separate call to a model from a different family than the fix agent, with
no tools; it sees REVIEW.md, the PR text and diff (as untrusted data) and
returns a JSON verdict.

    pr_check.py --pr .pr-in/<n>/pr.json --out check.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import ROOT, model_for  # noqa: E402
from llm import UNTRUSTED, ask_json, fence, prompt  # noqa: E402

SEVERITIES = ("blocking", "major", "minor", "nit")


def _findings(v: dict) -> None:
    v.setdefault("findings", [])
    if not isinstance(v["findings"], list):
        raise ValueError("findings must be a list")
    for f in v["findings"]:
        if f.get("severity") not in SEVERITIES:
            raise ValueError(f"finding severity must be one of {SEVERITIES}")


def validate_security(v: dict) -> None:
    if v.get("verdict") not in ("pass", "fail"):
        raise ValueError("verdict must be pass or fail")
    _findings(v)
    if any(f["severity"] in ("blocking", "major") for f in v["findings"]):
        v["verdict"] = "fail"


def validate_review(v: dict) -> None:
    if v.get("verdict") not in ("approve", "comment", "request_changes"):
        raise ValueError("verdict must be approve, comment or request_changes")
    _findings(v)
    if v["verdict"] == "approve" and any(f["severity"] in ("blocking", "major") for f in v["findings"]):
        v["verdict"] = "request_changes"
    v["merge_ok"] = bool(v.get("merge_ok")) and v["verdict"] == "approve"


def data_for(pr: dict) -> str:
    meta = {k: pr[k] for k in ("number", "title", "body", "author", "author_association", "is_agent_pr", "from_fork",
                               "labels", "files", "maintainer_only_paths", "diff_truncated", "linked_issues")}
    return UNTRUSTED + fence("PR_METADATA", meta) + "\n\n" + fence("DIFF", pr["diff"])


def run(role: str, system: str, data: str, validate) -> dict:
    model = model_for(role)
    try:
        return ask_json(model, system, data, validate)
    except (RuntimeError, ValueError) as exc:
        return {"verdict": "error", "summary": str(exc)[:300], "findings": [], "model": model}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    pr = json.loads(args.pr.read_text(encoding="utf-8"))
    review_md = (ROOT / "REVIEW.md").read_text(encoding="utf-8")
    data = data_for(pr)
    security = run("security", prompt("security-prompt.md"), data, validate_security)
    review = run("review", prompt("review-prompt.md") + "\n\n# REVIEW.md\n\n" + review_md, data, validate_review)
    if pr["diff_truncated"]:
        # Deterministic, not left to a model: what the checkers could not see cannot merge.
        security = {"verdict": "fail", "model": security.get("model"),
                    "summary": "The diff is too large to check automatically; a maintainer needs to review it.",
                    "findings": [{"severity": "blocking", "title": "diff too large for automated checks"}]
                    + list(security.get("findings") or [])}
        review["merge_ok"] = False
    out = {"pr": pr["number"], "fingerprint": pr["fingerprint"], "head_sha": pr["head_sha"],
           "is_agent_pr": pr["is_agent_pr"], "from_fork": pr["from_fork"], "author": pr["author"],
           "security": security, "review": review}
    args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"#{pr['number']}: security {security['verdict']}, review {review['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
