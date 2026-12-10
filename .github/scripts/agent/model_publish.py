# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Publish a model-watch run: keep the "[agent] model watch" tracking issue up to
date (report, plus the hashed list of models already seen), and open or update
one pull request that changes .github/agent/models.json when a role should move.

The PR changes a maintainer-only path, so it never merges automatically.

    model_publish.py seen-out FILE         write the seen list from the tracking issue
    model_publish.py publish --dir DIR     post the report; open/update the PR if DIR/changed is yes
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from common import BOT, LABEL_NEEDS_HUMAN, REPO, ROOT, gh, log, marker_line, neutralize, paginate, run_url, summary

TITLE = "[agent] model watch"
TOOLING_WORKFLOWS = ("validate-playbooks.yml", "check-website.yml", "test-playbooks.yml")
MARKER = "<!-- agent-models"
BRANCH = "agent/models"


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


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def open_pr(d: Path, report: str) -> str:
    changes = re.findall(r"^\| (\w+) \| `([^`]+)` \| \*\*`([^`]+)`\*\* \|", report, re.M)
    title = "Agent models: " + "; ".join(f"{r} → {to}" for r, _, to in changes)[:180]
    sh("git", "checkout", "-q", "-B", BRANCH, "HEAD")  # the job checks out main
    (ROOT / ".github/agent/models.json").write_bytes((d / "models.json").read_bytes())
    sh("git", "add", ".github/agent/models.json")
    # No AI attribution trailer, by repository rule.
    sh("git", "-c", "user.name=github-actions[bot]",
       "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
       "commit", "-q", "-m", f"{title}\n\n" + "\n".join(f"- {r}: {a} -> {b}" for r, a, b in changes))
    sh("git", "push", "-q", "--force", "origin", f"HEAD:refs/heads/{BRANCH}")
    body = (f"{neutralize(report, 60000)}\n\nThis changes `.github/agent/models.json`. Repository variables with the "
            "same names still override it. A maintainer merges this; it never merges automatically.\n\n"
            f"<sub>Opened by the model watch. [Run log]({run_url()}).</sub>")
    owner = REPO.split("/")[0]
    existing = gh("GET", f"/repos/{REPO}/pulls?head={owner}:{BRANCH}&state=open")
    if existing:
        pr = gh("PATCH", f"/repos/{REPO}/pulls/{existing[0]['number']}", {"title": title, "body": body})
    else:
        pr = gh("POST", f"/repos/{REPO}/pulls", {"title": title, "head": BRANCH, "base": "main", "body": body})
    gh("POST", f"/repos/{REPO}/issues/{pr['number']}/labels", {"labels": [LABEL_NEEDS_HUMAN]})
    # A push or PR made with the workflow token starts no workflows: start the checks it needs.
    for wf, ref, inputs in [(w, BRANCH, {}) for w in TOOLING_WORKFLOWS] + [("agent-pr.yml", "main",
                                                                             {"pr": str(pr["number"])})]:
        try:
            gh("POST", f"/repos/{REPO}/actions/workflows/{wf}/dispatches", {"ref": ref, "inputs": inputs})
        except RuntimeError as exc:
            log(f"::warning::dispatching {wf} failed: {str(exc)[:200]}")
    return pr["html_url"]


def publish(d: Path) -> int:
    report = (d / "report.md").read_text(encoding="utf-8")
    seen = ",".join(x for x in (d / "seen.txt").read_text().split() if re.fullmatch(r"[0-9a-f]{12}", x))
    changed = (d / "changed").read_text().strip() == "yes"
    pr_url = open_pr(d, report) if changed else ""
    body = neutralize(report, 55000)
    if pr_url:
        body += f"\n\n**Proposed change:** {pr_url}"
    body += f"\n\n<sub>Updated by the model watch. [Run log]({run_url()}).</sub>\n{MARKER} seen={seen} -->"
    issue = tracking_issue()
    if issue:
        gh("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {"body": body})
    else:
        gh("POST", f"/repos/{REPO}/issues", {"title": TITLE, "body": body})
    summary(report + (f"\n\nPR: {pr_url}" if pr_url else ""))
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
