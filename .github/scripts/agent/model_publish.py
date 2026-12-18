# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Publish a model-watch run to the "[agent] model watch" tracking issue: the
report, plus the hashed list of models already seen.

Model choice lives in repository variables, which a workflow cannot change. When
a role should move, the issue gets the needs-human label and a comment with the
`gh variable set` commands for a maintainer to run. The label comes off once a
later run recommends no change.

    model_publish.py seen-out FILE         write the seen list from the tracking issue
    model_publish.py publish --dir DIR     post the report; flag a maintainer if DIR/changed is yes
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from common import (login_of, BOT, LABEL_NEEDS_HUMAN, REPO, gh, log, marker_line, neutralize, paginate, run_url,
                    summary)

TITLE = "[agent] model watch"
MARKER = "<!-- agent-models"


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
    apply = re.search(r"### To apply.*?```\n(.*?)```", text, re.S)
    apply = apply.group(1) if apply else ""
    already = any(apply and apply in (c.get("body") or "") and login_of(c) == BOT
                  for c in paginate(f"/repos/{REPO}/issues/{n}/comments", limit=300))
    if changed and not already:
        # A comment notifies the people watching the issue; an edited body does not. Once per recommendation.
        gh("POST", f"/repos/{REPO}/issues/{n}/comments",
           {"body": f"**A model change is recommended. A maintainer needs to update the repository "
                    f"variables.**\n\n{text}\n\n<sub>[Run log]({run_url()}).</sub>"})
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
