# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Find the open PRs whose current changes have no agent check yet, and write
what the checker agents need. Every PR counts: human, agent and fork.

Runs on a GitHub-hosted runner with a read-only token and no LLM key. Never
checks out or runs PR code: the diff comes from the API as text.

A PR is due when no agent check comment carries the fingerprint of its current
diff. Updating a branch from main leaves the fingerprint alone, so that alone
does not cause a re-check; any change to the PR's own files does.

    pr_prefetch.py [--pr N | --head-sha SHA] [--force] --out .pr-in
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import verify_patch

from common import (COMPARE_FILE_LIMIT, BOT, BRANCH_PREFIX, CHECK_MARKER, ERROR_RE, LABEL_REVIEW_SKIP, MAX_ERROR_TRIES, REPO, attribution_findings, diff_fingerprint,
                    gh, is_writer, labels_of, log, maintainer_only, marker_line, own_comments, paginate, pinned_files, pr_paths,
                    summary,
                    write_output)

FEEDBACK_LIMIT = 3000
MAX_DIFF = 200_000
MAX_FILES = COMPARE_FILE_LIMIT   # the compare API lists no more; a bigger PR is never checked as complete
MAX_LINKED = 5
MATRIX_LIMIT = 250  # GitHub Actions matrix maximum is 256; the rest wait for the next sweep
FP_RE = re.compile(rf"^{re.escape(CHECK_MARKER)} fp=([0-9a-f]+) ")


def checked_fingerprints(n: int) -> set[str]:
    """Change sets already checked, and those whose checks errored MAX_ERROR_TRIES times."""
    out = set()
    for c in own_comments(n, CHECK_MARKER):
        line = marker_line(c["body"])
        m = FP_RE.match(line)
        if m:
            out.add(m.group(1))
        e = ERROR_RE.match(line)
        if e and int(e.group(2)) >= MAX_ERROR_TRIES:
            out.add(e.group(1))
    return out


def login(obj: dict | None) -> str:
    """A user's login; deleted accounts come back as null."""
    return ((obj or {}).get("user") or {}).get("login") or ""


def maintainer_feedback(n: int) -> list[dict]:
    """What people with write access already asked for on this PR: their reviews and
    inline comments, the newest 30, oldest first. The reviewer must check the current
    diff against it. If the history is too long to read whole, the last entry says so."""
    out, cut = [], False
    reviews = paginate(f"/repos/{REPO}/pulls/{n}/reviews", limit=FEEDBACK_LIMIT)
    inline = paginate(f"/repos/{REPO}/pulls/{n}/comments", limit=FEEDBACK_LIMIT)
    cut = len(reviews) >= FEEDBACK_LIMIT or len(inline) >= FEEDBACK_LIMIT
    for r in reviews:
        if login(r) and login(r) != BOT and (r.get("body") or r["state"] == "CHANGES_REQUESTED") and \
                is_writer(login(r)):
            out.append({"kind": "review", "state": r["state"], "author": login(r),
                        "body": (r.get("body") or "")[:2000], "at": r.get("submitted_at")})
    for c in inline:
        if login(c) and login(c) != BOT and is_writer(login(c)):
            out.append({"kind": "inline", "author": login(c), "path": c.get("path"),
                        "body": (c.get("body") or "")[:1000], "at": c.get("created_at")})
    out = sorted(out, key=lambda x: x.get("at") or "")[-30:]
    if cut:
        out.append({"kind": "note", "body": f"This PR has over {FEEDBACK_LIMIT} reviews or inline comments; "
                    "older maintainer feedback may be missing. Do not set merge_ok.", "at": None})
    return out


def bundle(pr: dict, files: list[dict], fp: str) -> dict:
    # Pinned to the head sha the fingerprint and the marker describe, not "whatever the PR is now".
    whole = True
    try:
        diff = gh("GET", f"/repos/{REPO}/compare/{pr['base']['sha']}...{pr['head']['sha']}",
                  accept="application/vnd.github.diff", raw=True)
    except RuntimeError as exc:
        # Too large for the API to render as one diff: show what there is; the checks fail it.
        log(f"#{pr['number']}: no full diff ({str(exc)[:200]})")
        diff = "\n".join(f"--- {f['filename']}\n{f.get('patch') or '(no patch shown)'}" for f in files)
        whole = False
    linked = []
    refs = dict.fromkeys(re.findall(r"(?i)\b(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)\s+#(\d+)", pr.get("body") or ""))
    for num in list(refs)[:MAX_LINKED]:
        issue = gh("GET", f"/repos/{REPO}/issues/{num}", ok404=True)
        if issue and "pull_request" not in issue:
            linked.append({"number": issue["number"], "title": issue["title"],
                           "body": (issue.get("body") or "")[:8000]})
    paths = pr_paths(files)
    truncated = not whole or len(diff) > MAX_DIFF or len(files) >= MAX_FILES
    return {
        "number": pr["number"],
        "url": pr["html_url"],
        "title": pr["title"],
        "body": (pr.get("body") or "")[:12000],
        "author": login(pr),
        "author_association": pr.get("author_association"),
        "is_agent_pr": pr["head"]["ref"].startswith(BRANCH_PREFIX) and login(pr) == BOT,
        "from_fork": pr["head"]["repo"] is None or pr["head"]["repo"]["full_name"] != REPO,
        "labels": sorted(labels_of(pr)),
        "head_sha": pr["head"]["sha"],
        "fingerprint": fp,
        "files": [{"filename": f["filename"], "status": f["status"], "additions": f["additions"],
                   "deletions": f["deletions"]} for f in files],
        "maintainer_only_paths": maintainer_only(paths),
        "diff": diff[:MAX_DIFF],
        "diff_truncated": truncated,
        "linked_issues": linked,
        "maintainer_feedback": maintainer_feedback(pr["number"]),
        # The same deterministic content checks the fix agent's patches get (verify_patch.py),
        # for every PR: each finding means a maintainer has to merge it.
        "automatic_findings": ([] if truncated else verify_patch.scan_diff(diff)) + attribution_findings(pr["number"], pr.get("body"), pr.get("title")),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=int, default=0)
    ap.add_argument("--head-sha", default="")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", type=Path, default=Path(".pr-in"))
    args = ap.parse_args()

    if args.pr:
        prs = [gh("GET", f"/repos/{REPO}/pulls/{args.pr}")]
    else:
        prs = paginate(f"/repos/{REPO}/pulls?state=open&sort=updated&direction=desc", limit=1000)
        if args.head_sha:
            prs = [p for p in prs if p["head"]["sha"] == args.head_sha]

    picked, notes = [], []
    for pr in prs:
        n = pr["number"]
        if pr["state"] != "open":
            notes.append((n, "not open"))
            continue
        if pr.get("draft"):
            notes.append((n, "draft"))
            continue
        if pr["base"]["ref"] != "main" or (pr["base"].get("repo") or {}).get("full_name") != REPO:
            notes.append((n, "not a PR into main"))
            continue
        if LABEL_REVIEW_SKIP in labels_of(pr):
            notes.append((n, LABEL_REVIEW_SKIP))
            continue
        # One PR's API error must not stop the sweep for the others.
        try:
            files, complete = pinned_files(pr)   # exactly this head, so the fingerprint matches the diff checked
            fp = diff_fingerprint(files)
            if not args.force and fp in checked_fingerprints(n):
                notes.append((n, "already checked at this change set"))
                continue
            if len(picked) >= MATRIX_LIMIT:
                notes.append((n, "over the per-run matrix limit; next sweep"))
                continue
            data = bundle(pr, files, fp)
            if not complete:
                data["diff_truncated"] = True
            # Drop the PR if it moved while we read it; the next event checks the new head.
            cur = gh("GET", f"/repos/{REPO}/pulls/{n}")
            if cur["head"]["sha"] != pr["head"]["sha"]:
                notes.append((n, "head moved while it was being read; the next run checks it"))
                continue
        except Exception as exc:  # noqa: BLE001
            notes.append((n, f"could not read it ({type(exc).__name__}: {str(exc)[:100]}); next sweep"))
            continue
        d = args.out / str(n)
        d.mkdir(parents=True, exist_ok=True)
        (d / "pr.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        picked.append(n)

    write_output("matrix", json.dumps(picked))
    write_output("count", str(len(picked)))
    lines = ["## Agent PR checks: selection", "", f"Checking: {', '.join(f'#{n}' for n in picked) or 'none'}"]
    if notes:
        lines += ["", "| Not checked | Why |", "|---|---|"] + [f"| #{n} | {w} |" for n, w in notes[:60]]
    summary("\n".join(lines))
    log(f"checking {picked}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
