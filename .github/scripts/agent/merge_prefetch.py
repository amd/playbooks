# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Deterministic half of the merge decision, for every open PR. No LLM here.

Runs on a GitHub-hosted runner with a write token (it updates branches, starts
checks and keeps a sticky status comment) and no LLM key. A PR goes on to the
final approver agent only when ALL of these hold:
  - it is not a draft and not labelled agent-hold or needs-human;
  - the security check passed and the review approved with merge_ok, both on
    the PR's current changes (diff fingerprint);
  - it changes nothing under the maintainer-only paths (the automation, CI,
    agent instructions), whoever wrote it;
  - an agent PR is agent-automerge-eligible (the deterministic patch checks passed);
  - a fork PR does not change a playbook with hardware tests (OrchestrAI does
    not run fork code);
  - the required checks passed on the head commit, and the hardware gate passed
    on the head or on an earlier commit followed only by merges from main;
  - it is up to date with main and has no conflicts.
Otherwise the status comment says what it is waiting for.

    merge_prefetch.py [--pr N] --out .merge-in
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from common import (BOT, BRANCH_PREFIX, CHECK_MARKER, GATE_MARKER, HARDWARE_CHECK, LABEL_AUTHORED, LABEL_ELIGIBLE,
                    LABEL_HOLD, LABEL_NEEDS_HUMAN, LABEL_NO_HW, REPO, REQUIRED_CHECKS, ROOT, diff_fingerprint,
                    find_comment, gh, labels_of, log, maintainer_only, marker_line, neutralize, paginate, run_url,
                    summary, upsert_comment, var, write_output)

# The workflow that produces each required check, so only a missing one is started.
CHECK_WORKFLOW = {"Playbook Structure & Contract Validation": "validate-playbooks.yml",
                  "Website Build Check": "check-website.yml",
                  "Test Gate (Required Tests)": "test-playbooks.yml"}
HARDWARE_TRIGGER_CHECK = "Detect & Trigger"
MAX_DIFF = 200_000
MAX_FILES = 3000
MATRIX_LIMIT = 250
CHECK_RE = re.compile(rf"^{re.escape(CHECK_MARKER)} fp=([0-9a-f]+) sha=([0-9a-f]+) security=(\w+) review=(\w+) "
                      r"merge_ok=(yes|no) -->$")
MERGEABLE = ("clean", "unstable", "has_hooks")


def check_state(sha: str, name: str) -> str | None:
    """Conclusion of the newest check run called `name` on `sha`, 'pending', or None."""
    q = name.replace(" ", "%20").replace("&", "%26").replace("(", "%28").replace(")", "%29")
    runs = gh("GET", f"/repos/{REPO}/commits/{sha}/check-runs?check_name={q}&per_page=30").get("check_runs", [])
    if not runs:
        return None
    newest = max(runs, key=lambda r: r.get("started_at") or "")
    return newest["conclusion"] if newest["status"] == "completed" else "pending"


def merged_from_main(commit: dict) -> bool:
    """A two-parent commit whose second parent is on main and that brings in main's
    version of every file it changes, and nothing of its own (no "evil merge")."""
    parents = commit.get("parents", [])
    if len(parents) != 2:
        return False
    main_side = parents[1]["sha"]
    if gh("GET", f"/repos/{REPO}/compare/main...{main_side}").get("status") not in ("behind", "identical"):
        return False
    cmp = gh("GET", f"/repos/{REPO}/compare/{parents[0]['sha']}...{commit['sha']}")
    changed = cmp.get("files", [])
    if len(changed) >= 300:  # the compare API truncates the list: cannot prove it, so do not reuse
        return False
    tree = gh("GET", f"/repos/{REPO}/git/trees/{main_side}?recursive=1")
    if tree.get("truncated"):
        return False
    blobs = {t["path"]: t["sha"] for t in tree.get("tree", []) if t["type"] == "blob"}
    return all((f["status"] == "removed" and f["filename"] not in blobs) or blobs.get(f["filename"]) == f.get("sha")
               for f in changed)


def hardware_state(n: int) -> str | None:
    """Hardware gate for the PR's own changes: on the head, or on an earlier PR
    commit when every later commit is a merge from main (which changes nothing
    of the PR's own). 'pending' while a run has started but the gate is not out."""
    commits = paginate(f"/repos/{REPO}/pulls/{n}/commits", limit=250)
    for c in reversed(commits):
        state = check_state(c["sha"], HARDWARE_CHECK)
        if state is not None:
            return state
        if check_state(c["sha"], HARDWARE_TRIGGER_CHECK) is not None:
            return "pending"
        if not merged_from_main(c):
            return None
    return None


def latest_check(n: int) -> dict | None:
    m = CHECK_RE.match(marker_line(find_comment(n, CHECK_MARKER) or ""))
    return {"fp": m.group(1), "security": m.group(3), "review": m.group(4), "merge_ok": m.group(5) == "yes"} if m else None


def tested_playbooks(paths: list[str]) -> list[str]:
    ids = sorted({m.group(1) for p in paths
                  for m in [re.match(r"(?:localized-playbooks/zh-CN/)?(?:playbooks/)?(?:core|supplemental)/([^/]+)/", p)]
                  if m})
    out = []
    for pb in ids:
        r = subprocess.run(["python3", ".github/scripts/build_test_matrix.py", "--mode", "playbook",
                            "--playbook-id", pb, "--keys"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip() not in ("", "[]"):
            out.append(pb)
    return out


def assess(pr: dict) -> tuple[str, str]:
    """('ready' | 'wait' | 'hold' | 'skip', reason)."""
    n, labs, head = pr["number"], labels_of(pr), pr["head"]["sha"]
    if pr.get("draft"):
        return "skip", "draft"
    if labs & {LABEL_HOLD, LABEL_NEEDS_HUMAN}:
        return "skip", "held for a maintainer (label)"
    is_agent = pr["head"]["ref"].startswith(BRANCH_PREFIX) and pr["user"]["login"] == BOT
    fork = pr["head"]["repo"] is None or pr["head"]["repo"]["full_name"] != REPO
    if is_agent and LABEL_AUTHORED not in labs:
        return "hold", "agent PR without the `agent-authored` label (publishing did not finish, or it was removed)"

    files = paginate(f"/repos/{REPO}/pulls/{n}/files", limit=MAX_FILES)
    if len(files) >= MAX_FILES:
        return "hold", "too many files for automated checks"
    paths = [f["filename"] for f in files]
    check = latest_check(n)
    if not check or check["fp"] != diff_fingerprint(files):
        return "wait", "waiting for the security check and review of the current changes"
    if check["security"] != "pass":
        return "skip", "security check did not pass"
    if check["review"] != "approve" or not check["merge_ok"]:
        return "skip", f"review is `{check['review']}`" + ("" if check["merge_ok"] else " without merge approval")
    blocked = maintainer_only(paths)
    if blocked:
        return "hold", "changes files only a maintainer merges: " + ", ".join(f"`{p}`" for p in blocked[:5])
    if is_agent and LABEL_ELIGIBLE not in labs:
        return "hold", "the patch checks flagged it for a maintainer"
    if fork and tested_playbooks(paths):
        return "hold", "a fork PR changing playbooks with hardware tests; OrchestrAI does not run fork code"

    full = gh("GET", f"/repos/{REPO}/pulls/{n}")
    state = full.get("mergeable_state")
    if state in (None, "unknown") or full.get("mergeable") is None:
        return "wait", "GitHub is still working out whether it can merge"
    if state == "dirty":
        return "hold", "conflicts with main"
    if state == "behind":
        if fork:
            return "wait", "behind main; the author needs to update the branch"
        try:
            gh("PUT", f"/repos/{REPO}/pulls/{n}/update-branch", {"expected_head_sha": head})
        except RuntimeError as exc:
            return "hold", f"behind main, and the branch could not be updated automatically: {str(exc)[:150]}"
        return "wait", "was behind main: branch updated, checks will run on the new head"
    # 'blocked' also means "required checks missing or running": decide on it after the checks.
    if state not in MERGEABLE + ("blocked",):
        return "wait", f"GitHub reports mergeable state `{state}`"

    states = {c: check_state(head, c) for c in REQUIRED_CHECKS}
    missing = [c for c, s in states.items() if s is None]
    if missing and not fork:
        started = []
        for c in missing:
            wf = CHECK_WORKFLOW[c]
            runs = gh("GET", f"/repos/{REPO}/actions/workflows/{wf}/runs?head_sha={head}&per_page=1")
            if not runs.get("workflow_runs"):
                gh("POST", f"/repos/{REPO}/actions/workflows/{wf}/dispatches", {"ref": pr["head"]["ref"]})
                started.append(wf)
        if started:
            return "wait", "required checks had not run on the head commit: started " + ", ".join(started)
        return "wait", "required checks are starting"
    if missing:
        return "wait", "required checks have not run on the head commit"
    if any(s == "pending" for s in states.values()):
        return "wait", "required checks are running"
    failed = [c for c, s in states.items() if s != "success"]
    if failed:
        return "hold", "required checks failed: " + ", ".join(failed)

    if not fork and LABEL_NO_HW not in labs:
        hw = hardware_state(n)
        if hw is None and (is_agent or tested_playbooks(paths)):
            return "wait", "waiting for the hardware tests (`Test Gate (Required)`) on this PR's changes"
        if hw == "pending":
            return "wait", "hardware tests are running"
        if hw not in (None, "success"):
            return "hold", f"hardware tests ended `{hw}`"
    if state == "blocked":
        return "hold", "every check passed, but GitHub still reports the PR as blocked by a branch rule (a required review?)"
    return "ready", "all checks passed; final approver agent deciding"


def bundle(pr: dict) -> dict:
    n = pr["number"]
    try:
        diff = gh("GET", f"/repos/{REPO}/compare/{pr['base']['sha']}...{pr['head']['sha']}",
                  accept="application/vnd.github.diff", raw=True)
    except RuntimeError:
        diff = "\0" * (MAX_DIFF + 1)  # too big to render: the approver step holds it without a model call
    return {"number": n, "title": pr["title"], "body": (pr.get("body") or "")[:12000], "author": pr["user"]["login"],
            "head_sha": pr["head"]["sha"], "head_ref": pr["head"]["ref"], "url": pr["html_url"],
            "is_agent_pr": pr["head"]["ref"].startswith(BRANCH_PREFIX) and pr["user"]["login"] == BOT,
            "checks_comment": find_comment(n, CHECK_MARKER) or "",
            "diff": diff[:MAX_DIFF].replace("\0", ""), "diff_truncated": len(diff) > MAX_DIFF}


def post_status(n: int, verdict: str, reason: str) -> None:
    body = (f"### Merge status: {verdict}\n\n{neutralize(reason, 3000)}\n\n<sub>Updated by the merge workflow ([run]({run_url()})). "
            f"Add `{LABEL_HOLD}` to stop automatic merging of this PR.</sub>\n{GATE_MARKER} -->")
    old = find_comment(n, GATE_MARKER)
    if old is None or old.split("<sub>")[0] != body.split("<sub>")[0]:
        upsert_comment(n, GATE_MARKER, body)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=int, default=0)
    ap.add_argument("--out", type=Path, default=Path(".merge-in"))
    args = ap.parse_args()
    off = var("AGENT_AUTOMERGE", "on").lower() in ("off", "false", "0")
    prs = [gh("GET", f"/repos/{REPO}/pulls/{args.pr}")] if args.pr else \
        paginate(f"/repos/{REPO}/pulls?state=open", limit=1000)
    ready, rows = [], []
    for pr in prs:
        if pr["state"] != "open":
            continue
        n = pr["number"]
        try:
            verdict, reason = assess(pr)
        except RuntimeError as exc:
            verdict, reason = "wait", f"could not assess: {str(exc)[:200]}"
        if verdict == "ready" and off:
            verdict, reason = "hold", "ready, but automatic merging is switched off (AGENT_AUTOMERGE=off)"
        rows.append((n, verdict, reason))
        if verdict != "skip" or find_comment(n, GATE_MARKER):
            post_status(n, {"ready": "ready for final approval", "wait": "waiting", "hold": "needs a maintainer",
                            "skip": "not merging automatically"}[verdict], reason)
        if verdict == "ready" and len(ready) < MATRIX_LIMIT:
            d = args.out / str(n)
            d.mkdir(parents=True, exist_ok=True)
            (d / "pr.json").write_text(json.dumps(bundle(pr), indent=2, ensure_ascii=False), encoding="utf-8")
            ready.append(n)
    write_output("matrix", json.dumps(ready))
    write_output("count", str(len(ready)))
    summary("## Agent merge gate\n\n| PR | State | Why |\n|---|---|---|\n"
            + "\n".join(f"| #{n} | {v} | {r} |" for n, v, r in rows))
    log(f"ready for final approval: {ready}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
