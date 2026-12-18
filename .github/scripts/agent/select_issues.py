# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Pick the open issues the fix agent works on tonight and write their context.

Runs on a GitHub-hosted runner with a read-only token and no LLM key. For each
picked issue it writes .agent-in/<n>/issue.json: the issue, its comments and the
playbooks it names, all as data for the agent to read (never instructions).

Every open issue is considered; there is no cap. An issue is skipped when:
  - it carries agent-skip, needs-human, needs-hardware, status::declined or new_playbook;
  - the agent already answered it (agent-declined or status::needs-info) and
    nobody but a bot has commented since: a reporter's reply brings it back;
  - an open PR from this automation (branch agent/issue-<n>) already fixes it;
  - a maintainer closed the earlier agent PR, unless they re-applied agent-fix.
Issues labelled agent-fix come first, then CI failures, then the oldest-updated.

    select_issues.py [--max N] [--issue N] --out .agent-in
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from common import (login_of, BOT, BRANCH_PREFIX, FIX_MARKER, LABEL_DECLINED, LABEL_FIX, LABEL_NEEDS_HUMAN, LABEL_SKIP, REPO,
                    ROOT, gh, is_writer, labels_of, log, paginate, summary, write_output)

SKIP_LABELS = {LABEL_SKIP, LABEL_NEEDS_HUMAN, "needs-hardware", "status::declined", "new_playbook"}
ANSWERED_LABELS = {LABEL_DECLINED, "status::needs-info"}
# A GitHub Actions matrix holds at most 256 jobs; a larger backlog continues the next night.
MATRIX_LIMIT = 250
MAX_BODY = 20000
MAX_COMMENTS = 30


def playbook_ids() -> set[str]:
    ids = set()
    for track in ("core", "supplemental"):
        for p in (ROOT / "playbooks" / track).glob("*/playbook.json"):
            ids.add(p.parent.name)
    return ids


def agent_prs() -> tuple[set[int], set[int]]:
    """Issue numbers with an open agent PR, and with an agent PR closed unmerged."""
    open_for, rejected_for = set(), set()
    for pr in paginate(f"/repos/{REPO}/pulls?state=all&sort=updated&direction=desc", limit=3000):
        ref = pr["head"]["ref"]
        head_repo = (pr["head"].get("repo") or {}).get("full_name")
        # Only PRs the automation opened count; a fork branch with the same name does not.
        if not ref.startswith(BRANCH_PREFIX) or login_of(pr) != BOT or head_repo != REPO:
            continue
        try:
            n = int(ref[len(BRANCH_PREFIX):].split("-")[0])
        except ValueError:
            continue
        if pr["state"] == "open":
            open_for.add(n)
        elif not pr.get("merged_at"):
            rejected_for.add(n)
    return open_for, rejected_for


def bundle(issue: dict, ids: set[str]) -> dict:
    # The newest comments: paginate() reads oldest first.
    comments = paginate(f"/repos/{REPO}/issues/{issue['number']}/comments", limit=3000)[-MAX_COMMENTS:]
    text = (issue.get("title") or "") + "\n" + (issue.get("body") or "")
    text += "\n".join(c.get("body") or "" for c in comments)
    named = sorted(i for i in ids if re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", text))
    return {
        "number": issue["number"],
        "url": issue["html_url"],
        "title": issue["title"],
        "labels": sorted(labels_of(issue)),
        "author": login_of(issue),
        "author_association": issue.get("author_association"),
        "created_at": issue["created_at"],
        "body": (issue.get("body") or "")[:MAX_BODY],
        "comments": [{"author": (c.get("user") or {}).get("login", "ghost"), "created_at": c["created_at"],
                      "body": (c.get("body") or "")[:MAX_BODY]} for c in comments],
        "playbooks_named": named,
    }


def quiet(n: int, issue: dict) -> bool:
    """answered_and_quiet, treating a failed permission lookup as quiet: the issue waits for
    the next sweep instead of stopping this one."""
    try:
        return answered_and_quiet(n, (issue.get("user") or {}).get("login", ""))
    except RuntimeError as exc:
        log(f"#{n}: could not read who replied ({str(exc)[:80]}); skipped this sweep")
        return True


def answered_and_quiet(n: int, author: str) -> bool:
    """True when the agent's last comment is newer than every reply from the issue's author or
    a writer. Anyone else's comment ("+1") does not put the issue back in the queue."""
    last_agent, last_human = "", ""
    for c in paginate(f"/repos/{REPO}/issues/{n}/comments", limit=3000):
        who = (c.get("user") or {}).get("login") or ""
        if who == BOT and FIX_MARKER in (c.get("body") or ""):
            last_agent = c["updated_at"]  # the comment is edited in place on each attempt
        elif not who.endswith("[bot]") and (who == author or is_writer(who)):
            last_human = max(last_human, c["created_at"])
    return bool(last_agent) and last_human <= last_agent


def rank(issue: dict) -> tuple:
    labs = labels_of(issue)
    return (0 if LABEL_FIX in labs else 1, 0 if "ci-test-failure" in labs else 1, issue["updated_at"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=0, help="0 = no limit")
    ap.add_argument("--issue", type=int, default=0)
    ap.add_argument("--out", type=Path, default=ROOT / ".agent-in")
    args = ap.parse_args()

    open_for, rejected_for = agent_prs()
    if args.issue:
        issue = gh("GET", f"/repos/{REPO}/issues/{args.issue}")
        candidates = [issue] if issue.get("state") == "open" and "pull_request" not in issue else []
        forced = True
    else:
        candidates = [i for i in paginate(f"/repos/{REPO}/issues?state=open", limit=500) if "pull_request" not in i]
        forced = False

    picked, skipped = [], []
    for issue in sorted(candidates, key=rank):
        n, labs = issue["number"], labels_of(issue)
        why = None
        if n in open_for:
            why = "an agent PR is already open"
        elif not forced and labs & SKIP_LABELS:
            why = "label " + ", ".join(sorted(labs & SKIP_LABELS))
        elif not forced and labs & ANSWERED_LABELS and LABEL_FIX not in labs and quiet(n, issue):
            why = "already answered; no reply since"
        elif n in rejected_for and LABEL_FIX not in labs and not forced:
            why = "a maintainer closed the earlier agent PR"
        if why:
            skipped.append((n, why))
            continue
        picked.append(issue)
        if (args.max and len(picked) >= args.max) or len(picked) >= MATRIX_LIMIT:
            break

    ids = playbook_ids()
    numbers = []
    for issue in picked:
        d = args.out / str(issue["number"])
        d.mkdir(parents=True, exist_ok=True)
        (d / "issue.json").write_text(json.dumps(bundle(issue, ids), indent=2, ensure_ascii=False), encoding="utf-8")
        numbers.append(issue["number"])

    write_output("matrix", json.dumps(numbers))
    write_output("count", str(len(numbers)))
    lines = ["## Agent fix: issue selection", "", f"Picked: {', '.join(f'#{n}' for n in numbers) or 'none'}", ""]
    if skipped:
        lines += ["| Skipped | Why |", "|---|---|"] + [f"| #{n} | {w} |" for n, w in skipped[:40]]
    summary("\n".join(lines))
    log(f"picked {numbers}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
