# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Publish a model-watch run to the "[agent] model watch" tracking issue: the
report, plus the hashed list of models already seen.

Model choice lives in repository variables, which a workflow cannot change. When
a role should move, the issue gets the needs-human label. It also gets a comment
with the `gh variable set` commands for a maintainer to run, unless the newest
such comment already holds every change the run recommends (a role, its current
model and the recommended one). So a run that repeats the newest recommendation,
or drops part of it because a maintainer applied it, adds no comment, while a
change that comes back after another is posted again. The label comes off at the
next run that recommends no change, which includes a week with nothing new to
evaluate.

    model_publish.py seen-out FILE         write the seen list from the tracking issue
    model_publish.py publish --dir DIR     post the report; flag a maintainer if DIR/changed is yes
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from common import (BOT, LABEL_NEEDS_HUMAN, REPO, gh, log, marker_line, neutralize, own_comments, paginate, run_url,
                    summary)

TITLE = "[agent] model watch"
MARKER = "<!-- agent-models"
# Ends each "model change is recommended" comment, with one key per recommended change.
REC_MARKER = "<!-- agent-models-rec"


def tracking_issue() -> dict | None:
    for i in paginate(f"/repos/{REPO}/issues?state=open&creator={BOT.replace('[', '%5B').replace(']', '%5D')}",
                      limit=300):
        if i["title"] == TITLE and "pull_request" not in i:
            return i
    return None


def seen_out(path: Path) -> int:
    issue = tracking_issue()
    line = marker_line(issue.get("body") or "") if issue else ""
    m = re.match(rf"^{re.escape(MARKER)} seen=([0-9a-f,]*) -->$", line)
    path.write_text("\n".join((m.group(1).split(",") if m and m.group(1) else [])), encoding="utf-8")
    log(f"seen list: {len(path.read_text().split())} models" if m else "no seen list yet (first run)")
    return 0


def recommended_keys(d: Path) -> set[str]:
    """A key per change this run recommends: the role, its current model and the recommended one, from
    recommended.json (model_watch.py). A model id can hold any character, so the key is a hash."""
    f = d / "recommended.json"
    rec = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return {hashlib.sha256(json.dumps([role, cur, to]).encode()).hexdigest()[:12] for role, (cur, to) in rec.items()}


def posted_keys(n: int) -> set[str] | None:
    """The keys on the newest recommendation comment on issue n, or None if it has none."""
    found = own_comments(n, REC_MARKER)
    if not found:
        return None
    m = re.fullmatch(rf"{re.escape(REC_MARKER)} ([0-9a-f,]*) -->", marker_line(found[0].get("body") or ""))
    return set(m.group(1).split(",")) - {""} if m else set()


def publish(d: Path) -> int:
    report = (d / "report.md").read_text(encoding="utf-8")
    seen = ",".join(x for x in (d / "seen.txt").read_text().split() if re.fullmatch(r"[0-9a-f]{12}", x))
    changed = (d / "changed").read_text().strip() == "yes"
    text = neutralize(report, 55000)
    body = f"{text}\n\n<sub>Updated by the model watch. [Run log]({run_url()}).</sub>\n{MARKER} seen={seen} -->"
    issue = tracking_issue()
    if issue:
        issue = gh("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {"body": body})
    else:
        issue = gh("POST", f"/repos/{REPO}/issues", {"title": TITLE, "body": body})
    n = issue["number"]
    # A comment notifies the people watching the issue; an edited body does not. Comment when this run
    # recommends a change the newest recommendation comment did not hold: a first recommendation, a new
    # model for a role, one that returns after another, or a role whose variable now holds another model.
    # A repeat, or what is left after a maintainer applied part of it, adds no comment. Without keys
    # (recommended.json missing or empty), there is nothing to compare: warn, and comment.
    keys = recommended_keys(d) if changed else set()
    if changed and not keys:
        log("::warning::recommended.json is missing or empty, so a repeated recommendation cannot be told "
            "from a new one; commenting")
    posted = posted_keys(n) if changed else None
    if changed and not (keys and posted is not None and keys <= posted):
        gh("POST", f"/repos/{REPO}/issues/{n}/comments",
           {"body": f"**A model change is recommended. A maintainer needs to update the repository "
                    f"variables.**\n\n{text}\n\n<sub>[Run log]({run_url()}).</sub>\n"
                    f"{REC_MARKER} {','.join(sorted(keys))} -->"})
    if changed:
        gh("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": [LABEL_NEEDS_HUMAN]})
    elif any(lb["name"] == LABEL_NEEDS_HUMAN for lb in issue.get("labels", [])):
        try:
            gh("DELETE", f"/repos/{REPO}/issues/{n}/labels/{LABEL_NEEDS_HUMAN}")
        except RuntimeError as exc:
            log(f"::warning::removing {LABEL_NEEDS_HUMAN} failed: {str(exc)[:200]}")
    summary(report)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("seen-out")
    a.add_argument("file", type=Path)
    b = sub.add_parser("publish")
    b.add_argument("--dir", type=Path, required=True)
    args = ap.parse_args()
    return seen_out(args.file) if args.cmd == "seen-out" else publish(args.dir)


if __name__ == "__main__":
    sys.exit(main())
