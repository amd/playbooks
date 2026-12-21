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
from llm import UNTRUSTED, NotConfigured, ask_json, fence, prompt, system  # noqa: E402

SEVERITIES = ("blocking", "major", "minor", "nit")


def _findings(v: dict) -> None:
    v.setdefault("findings", [])
    if not isinstance(v["findings"], list):
        raise ValueError("findings must be a list")
    for f in v["findings"]:
        if not isinstance(f, dict):
            raise ValueError("each finding must be an object")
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
    # Only a JSON true counts: bool("false") is True in Python.
    v["merge_ok"] = v.get("merge_ok") is True and v["verdict"] == "approve"


def data_for(pr: dict) -> str:
    meta = {k: pr.get(k) for k in ("number", "title", "body", "author", "author_association", "is_agent_pr", "from_fork",
                               "labels", "files", "maintainer_only_paths", "diff_truncated", "linked_issues",
                               "maintainer_feedback", "automatic_findings")}
    return UNTRUSTED + fence("PR_METADATA", meta) + "\n\n" + fence("DIFF", pr["diff"])


def run(role: str, build_system, data: str, validate) -> dict:
    """One checker. Resolving the model and building the prompt happen inside the try, so an
    unset model variable or a missing skill file becomes an error verdict instead of a crash."""
    model = ""
    try:
        model = model_for(role)
        return ask_json(model, build_system(), data, validate)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        what = "not configured: " if not model or isinstance(exc, (FileNotFoundError, NotConfigured)) else ""
        return {"verdict": "error", "summary": f"{what}{type(exc).__name__}: {str(exc)[:300]}", "findings": [],
                "model": model or "(not configured)"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    pr = json.loads(args.pr.read_text(encoding="utf-8"))
    data = data_for(pr)
    security = run("security", lambda: prompt("security-prompt.md"), data, validate_security)
    review = run("review", lambda: system("review-prompt.md", "playbook-authoring") + "\n\n# REVIEW.md\n\n"
                 + (ROOT / "REVIEW.md").read_text(encoding="utf-8"), data, validate_review)
    if pr["diff_truncated"]:
        # Deterministic, not left to a model: what the checkers could not see cannot merge.
        security = {"verdict": "fail", "model": security.get("model"),
                    "summary": "The diff is too large to check automatically; a maintainer needs to review it.",
                    "findings": [{"severity": "blocking", "title": "diff too large for automated checks"}]
                    + list(security.get("findings") or [])}
        review["merge_ok"] = False
    if pr.get("automatic_findings"):
        # Deterministic, not left to a model: new download sources, risky commands and the like need a maintainer.
        review["merge_ok"] = False
        review["findings"] = list(review.get("findings") or []) + [
            {"severity": "minor", "file": f.split(":", 1)[0], "line": 0,
             "message": "Needs a maintainer (automatic check): " + f.split(":", 1)[-1].strip()}
            for f in pr["automatic_findings"][:20]]
    out = {"pr": pr["number"], "fingerprint": pr["fingerprint"], "head_sha": pr["head_sha"],
           "is_agent_pr": pr["is_agent_pr"], "from_fork": pr["from_fork"], "author": pr["author"],
           "security": security, "review": review}
    args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"#{pr['number']}: security {security['verdict']}, review {review['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
