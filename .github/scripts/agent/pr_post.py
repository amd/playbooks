# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Publish one PR's security check and review: a sticky comment, the agent/gate
commit status, and a GitHub review on human PRs.

Runs on a GitHub-hosted runner with a write token and no LLM key.

  security fail or review request_changes -> status failure; "changes requested"
                                             review (human PRs); needs-human (agent PRs)
  security pass and review approve        -> status success; approving review (human PRs);
                                             the merge workflow takes it from there
  review comment                          -> status success with comments, no approval
  a checker errored                       -> status pending; retried on the next sweep

    pr_post.py --check check.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from common import (BOT, CHECK_MARKER, LABEL_NEEDS_HUMAN, REPO, gh, log, neutralize, run_url, set_status, summary,
                    upsert_comment)

ICON = {"blocking": "🔴", "major": "🟠", "minor": "🟡", "nit": "⚪"}
SECURITY_HEAD = {"pass": "✅ pass", "fail": "🔴 **fail**", "error": "⚠️ did not run"}
REVIEW_HEAD = {"approve": "✅ approve", "comment": "💬 comments, nothing blocking",
               "request_changes": "🔴 **changes requested**", "error": "⚠️ did not run"}


def table(findings: list[dict]) -> list[str]:
    if not findings:
        return []
    rows = ["| | Where | Finding |", "|---|---|---|"]
    for f in findings[:40]:
        where = str(f.get("file", ""))
        if f.get("line"):
            where += f":{f['line']}"
        msg = neutralize(str(f.get("message", "")), 800).replace("|", "\\|").replace("\n", " ")
        rows.append(f"| {ICON.get(f.get('severity'), '•')} | `{neutralize(where, 200)}` | {msg} |")
    return rows + [""]


def render(c: dict, outcome: str) -> str:
    s, r = c["security"], c["review"]
    errored = s["verdict"] == "error" or r["verdict"] == "error"
    marker = (f"{CHECK_MARKER}-error sha={c['head_sha']} -->" if errored else
              f"{CHECK_MARKER} fp={c['fingerprint']} sha={c['head_sha']} security={s['verdict']} "
              f"review={r['verdict']} merge_ok={'yes' if r.get('merge_ok') else 'no'} -->")
    lines = [f"### Automated checks: {outcome}", "",
             f"**Security check** ({neutralize(s.get('model', ''), 60)}): {SECURITY_HEAD.get(s['verdict'], s['verdict'])}",
             "", neutralize(s.get("summary", ""), 3000), ""] + table(s.get("findings", [])) + [
             f"**Review** ({neutralize(r.get('model', ''), 60)}): {REVIEW_HEAD.get(r['verdict'], r['verdict'])}",
             "", neutralize(r.get("summary", ""), 3000), ""] + table(r.get("findings", []))
    lines.append(f"<sub>Checked commit {c['head_sha'][:7]}. Two independent agents, neither of which wrote this "
                 f"change. [Run log]({run_url()}). A maintainer's decision always wins.</sub>")
    lines.append(marker)
    return "\n".join(lines)


def rv_event(state: str) -> str:
    return {"APPROVED": "APPROVE", "CHANGES_REQUESTED": "REQUEST_CHANGES"}.get(state, "")


def try_call(n: int, what: str, method: str, path: str, body: dict) -> None:
    """Reviews and labels are best-effort: a refusal is logged, never fatal."""
    try:
        gh(method, path, body)
    except RuntimeError as exc:
        log(f"::warning::#{n}: could not {what}: {str(exc)[:300]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", type=Path, required=True)
    args = ap.parse_args()
    c = json.loads(args.check.read_text(encoding="utf-8"))
    n, sha = c["pr"], c["head_sha"]
    pr = gh("GET", f"/repos/{REPO}/pulls/{n}")
    if pr["state"] != "open":
        log(f"#{n} is no longer open")
        return 0
    stale = pr["head"]["sha"] != sha
    if stale:
        log(f"#{n} moved on to {pr['head']['sha'][:7]}; recording this check of {sha[:7]} without a review")
    s, r = c["security"]["verdict"], c["review"]["verdict"]
    human = pr["user"]["login"] != BOT

    if "error" in (s, r):
        outcome, state, desc, event = "incomplete, will retry", "pending", \
            "An agent check did not complete; retrying on the next sweep", None
    elif s == "fail" or r == "request_changes":
        why = "security check failed" if s == "fail" else "review requested changes"
        outcome, state, desc, event = "blocked", "failure", f"Blocked: {why}", "REQUEST_CHANGES"
    else:
        outcome = "passed" if r == "approve" else "passed with comments"
        state, desc = "success", "Security check passed; review " + ("approved" if r == "approve" else "commented")
        event = "APPROVE" if r == "approve" else None
    # The status is per commit, so it is right even for a superseded head.
    set_status(sha, state, desc, run_url() if state == "pending" else pr["html_url"])
    # The comment carries the fingerprint marker; write it before anything that can fail.
    upsert_comment(n, CHECK_MARKER, render(c, outcome))

    if stale:
        pass
    elif not human:
        if outcome == "blocked":
            try_call(n, "label needs-human", "POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": [LABEL_NEEDS_HUMAN]})
    else:
        # An earlier approval or block from this automation no longer applies to this head.
        for rv in gh("GET", f"/repos/{REPO}/pulls/{n}/reviews?per_page=100") or []:
            if (rv.get("user") or {}).get("login") == BOT and rv.get("state") in ("APPROVED", "CHANGES_REQUESTED") \
                    and (rv.get("commit_id") != sha or event != rv_event(rv["state"])):
                try_call(n, "dismiss an earlier automated review", "PUT",
                         f"/repos/{REPO}/pulls/{n}/reviews/{rv['id']}/dismissals",
                         {"message": "Superseded by a newer automated check.", "event": "DISMISS"})
        if event == "REQUEST_CHANGES":
            try_call(n, "request changes", "POST", f"/repos/{REPO}/pulls/{n}/reviews", {"commit_id": sha,
                     "event": event, "body": f"Automated checks: {desc[9:]}. Details in the checks comment on this PR."})
        elif event == "APPROVE":
            try_call(n, "approve", "POST", f"/repos/{REPO}/pulls/{n}/reviews", {"commit_id": sha, "event": event,
                     "body": "Automated checks passed: security check and review. Merging is decided separately "
                             "once every test has passed."})
    summary(f"- #{n}: security {s}, review {r} → {outcome}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
