# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Carry out the final approver's decision on one PR: merge it, or hold it for a
maintainer. Runs on a GitHub-hosted runner with a write token and no LLM key.

Merges only if the head commit is still the one every gate and agent looked at.

    merge_act.py --decision decision.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from common import (login_of, BOT, BRANCH_PREFIX, GATE_MARKER, LABEL_HOLD, LABEL_MERGED, LABEL_NEEDS_HUMAN, REPO,
                    attribution_findings, gh, log, neutralize, run_url, summary, upsert_comment, var)
from merge_prefetch import latest_check, maintainer_changes_requested

POST_MERGE_WORKFLOWS = ("playbook-metadata.yml", "regen-issue-template.yml")


def note(n: int, title: str, text: str) -> None:
    upsert_comment(n, GATE_MARKER, f"### Merge status: {title}\n\n{text}\n\n<sub>[Run]({run_url()}). "
                                   f"Add `{LABEL_HOLD}` to stop automatic merging of this PR.</sub>\n{GATE_MARKER} -->")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--decision", type=Path, required=True)
    args = ap.parse_args()
    d = json.loads(args.decision.read_text(encoding="utf-8"))
    n, sha = d["pr"], d["head_sha"]
    pr = gh("GET", f"/repos/{REPO}/pulls/{n}")
    model = neutralize(d.get("model", ""), 60)
    reason = neutralize(d.get("reason", ""), 3000)
    if pr["state"] != "open" or pr["head"]["sha"] != sha:
        log(f"#{n} changed since the decision; the next pass decides again")
        return 0
    labels = {lab["name"] for lab in pr.get("labels", [])}
    if pr.get("draft") or labels & {LABEL_HOLD, LABEL_NEEDS_HUMAN}:
        log(f"#{n} became a draft or was labelled {LABEL_HOLD}/{LABEL_NEEDS_HUMAN} after the gate pass; not acting")
        return 0
    if d["decision"] == "error":
        if d.get("config_error"):
            note(n, "waiting", f"The final approver is not configured: {neutralize(d.get('reason', ''), 300).rstrip('.')}. "
                               "A maintainer needs to fix the repository settings (see `.github/agent/README.md`); "
                               "trying again on the next pass.")
        else:
            note(n, "waiting", f"The final approver ({model}) did not answer; trying again on the next pass.")
        return 0
    if d["decision"] != "merge":
        gh("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": [LABEL_NEEDS_HUMAN]})
        note(n, "needs a maintainer", f"The final approver ({model}) held this PR: {reason}")
        summary(f"- #{n}: held by the final approver")
        return 0
    if var("AGENT_AUTOMERGE", "on").lower() in ("off", "false", "0"):
        note(n, "approved, not merged", f"The final approver ({model}) would merge: {reason}\n\n"
                                         "Automatic merging is switched off (AGENT_AUTOMERGE=off).")
        return 0

    # A maintainer may have asked for changes since the gate pass.
    requested = maintainer_changes_requested(n)
    if requested:
        note(n, "needs a maintainer", "A maintainer requested changes (" + ", ".join(requested) + "); not merging.")
        return 0
    if attribution_findings(n, pr.get("body"), pr.get("title")):
        note(n, "needs a maintainer", "The AI attribution check did not pass (title, description or commit messages); "
                                      "not merging.")
        return 0
    if (pr.get("base") or {}).get("ref") != "main":
        log(f"#{n} no longer targets main; not merging")
        return 0
    # The verdict the gate saw must still be the newest one: a forced re-check may have changed it.
    check = latest_check(n)
    if not check or check["security"] != "pass" or check["review"] != "approve" or not check["merge_ok"]:
        note(n, "waiting", "The newest agent check no longer approves merging; not merging.")
        return 0

    # Another PR may have merged earlier in this same pass; then this one is behind main now.
    if pr.get("mergeable_state") not in ("clean", "unstable", "has_hooks"):
        note(n, "waiting", "Approved, but main moved since the checks ran. The next pass updates the branch "
                           "and checks it again.")
        return 0
    method = var("AGENT_MERGE_METHOD", "squash")
    try:
        gh("PUT", f"/repos/{REPO}/pulls/{n}/merge", {"merge_method": method, "sha": sha,
                                                       "commit_title": f"{pr['title']} (#{n})"})
    except RuntimeError as exc:
        note(n, "waiting", f"GitHub refused the merge ({neutralize(str(exc), 300)}); trying again on the next pass.")
        return 0
    note(n, "merged", f"Merged after the security check, the review, every required and hardware check, and the "
                      f"final approver ({model}): {reason}")
    agent_pr = pr["head"]["ref"].startswith(BRANCH_PREFIX) and login_of(pr) == BOT
    try:
        if agent_pr:
            gh("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": [LABEL_MERGED]})
            gh("DELETE", f"/repos/{REPO}/git/refs/heads/{pr['head']['ref']}", ok404=True)
        # A merge made with GITHUB_TOKEN does not fire push workflows; start the ones main relies on.
        for wf in POST_MERGE_WORKFLOWS:
            gh("POST", f"/repos/{REPO}/actions/workflows/{wf}/dispatches", {"ref": "main"})
    except RuntimeError as exc:
        log(f"::warning::#{n}: merged, but a follow-up step failed: {str(exc)[:300]}")
    summary(f"- #{n}: merged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
