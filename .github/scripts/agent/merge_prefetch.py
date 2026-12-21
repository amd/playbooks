# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Deterministic half of the merge decision, for every open PR. No LLM here.

Runs on a GitHub-hosted runner with a write token (it updates branches, starts
checks and keeps a sticky status comment) and no LLM key. A PR goes on to the
final approver agent only when ALL of these hold:
  - it is not a draft and not labelled agent-hold or needs-human, and the last
    change to either label was not a removal by someone without write access;
  - no writer's latest review on it is "changes requested" (a history too long
    to read whole holds it);
  - no commit message and not the description carries AI attribution (250 or
    more commits also holds: GitHub lists only a PR's newest 250);
  - the security check passed and the review approved with merge_ok, both on
    the PR's current changes (diff fingerprint);
  - it changes nothing under the maintainer-only paths (the automation, CI,
    agent instructions), whoever wrote it;
  - an agent PR is agent-automerge-eligible (the deterministic patch checks passed),
    and that label was added by the automation or someone with write access;
  - a fork PR changes nothing that hardware CI would run after the merge: no
    playbook with hardware tests, no file with test tags, no shared dependency
    step (OrchestrAI does not run fork code, but the nightly runs main);
  - agent-no-hw-tests skips the hardware wait only when the automation or a
    writer added it;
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
import urllib.parse
from pathlib import Path

from common import (login_of, BOT, BRANCH_PREFIX, CHECK_MARKER, GATE_MARKER, HARDWARE_CHECK, LABEL_AUTHORED, LABEL_ELIGIBLE,
                    FIX_MARKER, LABEL_HOLD, STATUS_CONTEXT, LABEL_NEEDS_HUMAN, LABEL_NO_HW, REPO, REQUIRED_CHECKS, ROOT, attribution_findings,
                    diff_fingerprint, find_comment, gh, is_writer, label_events, labels_of, last_label_actor, log,
                    maintainer_only, marker_line, neutralize, paginate, pinned_files, playbooks_requiring, pr_paths,
                    removed_by_outsider, run_url, set_status, summary,
                    upsert_comment, var,
                    write_output)

# The workflow that produces each required check, so only a missing one is started.
CHECK_WORKFLOW = {"Playbook Structure & Contract Validation": "validate-playbooks.yml",
                  "Website Build Check": "check-website.yml",
                  "Test Gate (Required Tests)": "test-playbooks.yml"}
HARDWARE_TRIGGER_CHECK = "Detect & Trigger"
HARDWARE_WORKFLOW = "test-playbooks-orchestrai.yml"
MAX_DIFF = 200_000
MATRIX_LIMIT = 250
CHECK_RE = re.compile(rf"^{re.escape(CHECK_MARKER)} fp=([0-9a-f]+) sha=([0-9a-f]+) security=(\w+) review=(\w+) "
                      r"merge_ok=(yes|no) -->$")
MERGEABLE = ("clean", "unstable", "has_hooks")
HW_TAG = re.compile(r"<!--\s*@(test|setup|prereq|require|device|os|var)\b")
MAX_FORK_FILES = 50
REVIEW_LIMIT = 3000
PLAYBOOK_DIR = re.compile(r"(?:localized-playbooks/[^/]+/)?(?:playbooks/)?(?:core|supplemental)/([^/]+)/")
DEPENDENCIES = re.compile(r"(?:localized-playbooks/[^/]+/)?playbooks/dependencies/|(?:localized-playbooks/[^/]+/)?dependencies/"
                          r"|playbooks/dependency-versions\.json$")


def check_state(sha: str, name: str) -> str | None:
    """Conclusion of the newest check run called `name` on `sha`, 'pending', or None."""
    q = name.replace(" ", "%20").replace("&", "%26").replace("(", "%28").replace(")", "%29")
    runs = gh("GET", f"/repos/{REPO}/commits/{sha}/check-runs?check_name={q}&per_page=30").get("check_runs", [])
    if not runs:
        return None
    newest = max(runs, key=lambda r: r.get("started_at") or "")
    return newest["conclusion"] if newest["status"] == "completed" else "pending"


HW_EVENTS = ("pull_request",)   # plus dispatches by this automation (publish.py, the gate itself)


def hardware_check_state(sha: str) -> str | None:
    """The hardware gate on `sha`, counting only runs that tested this PR as a PR: the
    pull_request run, or a dispatch by this automation. A writer's debugging dispatch (one
    device, or playbook_ref=main) lands on the same sha and must not override a failure."""
    q = HARDWARE_CHECK.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
    runs = gh("GET", f"/repos/{REPO}/commits/{sha}/check-runs?check_name={q}&filter=all&per_page=100") \
        .get("check_runs", [])
    good, events = [], {}
    for r in runs:
        suite = (r.get("check_suite") or {}).get("id")
        if suite not in events:
            wr = (gh("GET", f"/repos/{REPO}/actions/runs?check_suite_id={suite}").get("workflow_runs") or [{}])[0]
            events[suite] = wr.get("event") in HW_EVENTS or (
                wr.get("event") == "workflow_dispatch" and (wr.get("triggering_actor") or wr.get("actor") or {})
                .get("login") == BOT)
        if events[suite]:
            good.append(r)
    if not good:
        return None
    newest = max(good, key=lambda r: r.get("started_at") or "")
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
    return all(((f["status"] == "removed" and f["filename"] not in blobs) or blobs.get(f["filename"]) == f.get("sha"))
               # a rename also deletes its old path: main must not have that file either
               and not (f.get("previous_filename") and f["previous_filename"] in blobs)
               for f in changed)


def bot_update_merge(commit: dict) -> bool:
    """A merge from main that this automation made with update-branch. It can differ from main
    where main and the PR changed the same file, so the hardware gate re-runs on it. The bot
    author alone proves nothing (a commit email can be forged, and any workflow's GITHUB_TOKEN
    commits as the same bot), so what the merge brings in on top of the PR side must also pass
    the same content checks as an agent patch, against main."""
    parents = commit.get("parents", [])
    if len(parents) != 2 or (commit.get("author") or {}).get("login") != BOT:
        return False
    if gh("GET", f"/repos/{REPO}/compare/main...{parents[1]['sha']}").get("status") not in ("behind", "identical"):
        return False
    diff = gh("GET", f"/repos/{REPO}/compare/{parents[0]['sha']}...{commit['sha']}",
              accept="application/vnd.github.diff", raw=True)
    import verify_patch  # noqa: PLC0415  (only the merge gate needs it here)
    return not verify_patch.scan_diff(diff)


def hardware_state(n: int) -> str | None:
    """Hardware gate for the PR's own changes: on the head, or on an earlier PR commit when
    every later commit is a clean merge from main (which changes nothing of the PR's own).
    'pending' while a run has started but the gate is not out. None when nothing covers the
    head, so it needs a run. A failure stays a failure even behind a later merge: only a new
    run on the head clears it."""
    commits = paginate(f"/repos/{REPO}/pulls/{n}/commits", limit=250)
    clean = True
    for c in reversed(commits):
        state = hardware_check_state(c["sha"])
        if state is not None:
            if state not in ("success", "pending"):
                return state
            return state if clean else None
        if clean and check_state(c["sha"], HARDWARE_TRIGGER_CHECK) is not None:
            return "pending"
        if not merged_from_main(c):
            clean = False
    return None


def start_hardware(pr: dict, playbooks: list[str]) -> str:
    """Dispatch the hardware tests for a same-repo PR's head (after a branch update, nothing
    starts them: a GITHUB_TOKEN push runs no pull_request workflows)."""
    head = pr["head"]["sha"]
    runs = gh("GET", f"/repos/{REPO}/actions/workflows/{HARDWARE_WORKFLOW}/runs?head_sha={head}&per_page=100")
    # The same runs hardware_check_state counts; a writer's debugging dispatch does not stand in for one.
    if any(r.get("event") in HW_EVENTS or (r.get("event") == "workflow_dispatch" and
           (r.get("triggering_actor") or r.get("actor") or {}).get("login") == BOT)
           for r in runs.get("workflow_runs") or []):
        return "hardware tests are starting on the head commit"
    gh("POST", f"/repos/{REPO}/actions/workflows/{HARDWARE_WORKFLOW}/dispatches",
       {"ref": pr["head"]["ref"], "inputs": {"playbook_id": ",".join(playbooks), "platform": "all",
                                             "playbook_ref": head}})
    return "started the hardware tests on the head commit (" + ", ".join(playbooks[:5]) + ")"


def latest_check(n: int) -> dict | None:
    m = CHECK_RE.match(marker_line(find_comment(n, CHECK_MARKER) or ""))
    return {"fp": m.group(1), "security": m.group(3), "review": m.group(4), "merge_ok": m.group(5) == "yes"} if m else None


def tested_playbooks(paths: list[str]) -> list[str]:
    ids = sorted({m.group(1) for p in paths for m in [PLAYBOOK_DIR.match(p)] if m} | set(playbooks_requiring(paths)))
    out = []
    for pb in ids:
        r = subprocess.run(["python3", ".github/scripts/build_test_matrix.py", "--mode", "playbook",
                            "--playbook-id", pb, "--keys"], cwd=ROOT, capture_output=True, text=True)
        # Fails closed: a playbook main does not know yet (a new one) counts as tested.
        if r.returncode != 0 or r.stdout.strip() not in ("", "[]"):
            out.append(pb)
    return out


def carry_gate_status(head: str, check: dict, url: str) -> None:
    """The agents checked these exact changes on an earlier commit; the head only differs by a
    merge from main (same fingerprint), so it gets the same agent/gate result without asking the
    models again. Without this a required agent/gate would leave the PR blocked after every
    branch update."""
    statuses = gh("GET", f"/repos/{REPO}/commits/{head}/statuses?per_page=100") or []
    if any(s.get("context") == STATUS_CONTEXT for s in statuses):
        return
    ok = check["security"] == "pass" and check["review"] != "request_changes"
    set_status(head, "success" if ok else "failure",
               "Same changes as the last agent check" + ("" if ok else " (blocked)"), url)


def agent_commits_unchecked(n: int, body: str | None) -> str | None:
    """Why an agent PR has commits the patch checks never saw, or None. publish.py records the
    commit it checked in the PR body; every other commit must be a clean merge from main."""
    m = re.search(rf"^{re.escape(FIX_MARKER)} .*\bhead=([0-9a-f]{{40}})\b", marker_line(body or ""))
    if not m:
        return "the PR body does not record which commit the patch checks passed"
    commits = paginate(f"/repos/{REPO}/pulls/{n}/commits", limit=250)
    if len(commits) >= 250 or m.group(1) not in {c["sha"] for c in commits}:
        return "the commit the patch checks passed is no longer on the branch"
    for c in commits:
        if c["sha"] != m.group(1) and not merged_from_main(c) and not bot_update_merge(c):
            return f"commit {c['sha'][:7]} was added after the patch checks ran"
    return None


def maintainer_changes_requested(n: int) -> list[str]:
    """People with write access whose latest review on the PR is 'changes requested'.
    Fails closed: a review history too long to read whole counts as a request."""
    reviews = paginate(f"/repos/{REPO}/pulls/{n}/reviews", limit=REVIEW_LIMIT)
    if len(reviews) >= REVIEW_LIMIT:
        return [f"(over {REVIEW_LIMIT} reviews, too many to read)"]
    latest: dict[str, str] = {}
    for r in reviews:
        if login_of(r) != BOT and r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login_of(r)] = r["state"]
    return sorted(u for u, s in latest.items() if s == "CHANGES_REQUESTED" and is_writer(u))


def wires_hardware(path: str, text: str) -> bool:
    """A file that hardware CI would act on: test tags, or a playbook.json that lists platforms."""
    if HW_TAG.search(text):
        return True
    if path.endswith("playbook.json"):
        try:
            data = json.loads(text)
        except ValueError:
            return True   # cannot tell: treat as wired
        return isinstance(data, dict) and any(data.get(k) for k in ("tested_platforms", "required_platforms"))
    return False


def fork_hardware_reason(head: str, files: list[dict]) -> str | None:
    """Why a fork PR's changes would run on lab machines once merged, or None.
    Checked on the PR's own files at its head, so a new playbook counts too."""
    # A rename counts on both sides: moving a tested playbook's file away changes what CI runs.
    paths = pr_paths(files)
    if any(DEPENDENCIES.match(p) for p in paths):
        return "changes shared dependency steps that tested playbooks include"
    if tested_playbooks(paths):
        return "changes playbooks with hardware tests"
    cands = [f["filename"] for f in files if f["status"] != "removed"
             and f["filename"].startswith(("playbooks/", "localized-playbooks/"))
             and f["filename"].endswith((".md", ".json"))]
    if len(cands) > MAX_FORK_FILES:
        return "changes too many playbook files to check for hardware tests"
    for p in cands:
        text = gh("GET", f"/repos/{REPO}/contents/{urllib.parse.quote(p)}?ref={head}",
                  accept="application/vnd.github.raw", raw=True)
        if wires_hardware(p, text):
            return f"`{p}` has hardware test wiring"
    return None


def assess(pr: dict) -> tuple[str, str]:
    """('ready' | 'wait' | 'hold' | 'skip', reason)."""
    n, labs, head = pr["number"], labels_of(pr), pr["head"]["sha"]
    if pr.get("draft"):
        return "skip", "draft"
    base = pr.get("base") or {}
    if base.get("ref") != "main" or (base.get("repo") or {}).get("full_name") != REPO:
        # A PR into another branch would reach main later as part of someone else's PR.
        return "skip", "not a PR into main"
    if labs & {LABEL_HOLD, LABEL_NEEDS_HUMAN}:
        return "skip", "held for a maintainer (label)"
    is_agent = pr["head"]["ref"].startswith(BRANCH_PREFIX) and login_of(pr) == BOT
    fork = pr["head"]["repo"] is None or pr["head"]["repo"]["full_name"] != REPO
    if is_agent and LABEL_AUTHORED not in labs:
        return "hold", "agent PR without the `agent-authored` label (publishing did not finish, or it was removed)"
    author = (pr.get("user") or {}).get("login")
    if not is_agent and not is_writer(author):
        return "hold", "opened by someone without write access: the agents' checks are advice, and a " \
                       "maintainer reviews and merges it"
    if not is_agent and pr["head"]["ref"].startswith(BRANCH_PREFIX):
        return "hold", "a PR from an agent branch that the automation did not open"
    # Labels steer the gate, and triage access is enough to change them: trust only the bot and writers.
    events = label_events(n)
    if events is None:
        return "hold", "the label history is too long to check who changed the labels"
    for lab in (LABEL_HOLD, LABEL_NEEDS_HUMAN):
        if removed_by_outsider(events, lab):
            return "hold", f"`{lab}` was removed by someone without write access; a maintainer needs to look " \
                           "(adding and removing it again clears this)"
    requested = maintainer_changes_requested(n)
    if requested:
        return "hold", "a maintainer requested changes (" + ", ".join(requested) + "); they need to approve or " \
                       "dismiss their review"
    # Commit messages and the description can change without changing the diff, so read them every pass.
    attributed = attribution_findings(n, pr.get("body"), pr.get("title"))
    if attributed:
        return "hold", ("the AI attribution check did not pass (this repository does not allow AI attribution): "
                        + "; ".join(attributed[:3]))

    # Pinned to this head: a push between reading the list and reading the files cannot slip in.
    files, complete = pinned_files(pr)
    if not complete:
        return "hold", "too many files for automated checks"
    paths = pr_paths(files)   # a rename moves the old path too: .github/x.yml -> playbooks/... deletes x.yml
    check = latest_check(n)
    if not check or check["fp"] != diff_fingerprint(files):
        return "wait", "waiting for the security check and review of the current changes"
    carry_gate_status(head, check, pr["html_url"])
    if check["security"] != "pass":
        return "skip", "security check did not pass"
    if check["review"] != "approve" or not check["merge_ok"]:
        return "skip", f"review is `{check['review']}`" + ("" if check["merge_ok"] else " without merge approval")
    blocked = maintainer_only(paths)
    if blocked:
        return "hold", "changes files only a maintainer merges: " + ", ".join(f"`{p}`" for p in blocked[:5])
    if is_agent and (LABEL_ELIGIBLE not in labs or not is_writer(last_label_actor(events, LABEL_ELIGIBLE))):
        return "hold", "the patch checks flagged it for a maintainer"
    if is_agent:
        why = agent_commits_unchecked(n, pr.get("body"))
        if why:
            return "hold", f"{why}; the deterministic patch checks only ran on the agent's own commit"
    if fork:
        why = fork_hardware_reason(head, files)
        if why:
            return "hold", f"a fork PR that {why}; OrchestrAI does not run fork code, so a maintainer decides"

    full = gh("GET", f"/repos/{REPO}/pulls/{n}")
    if full["head"]["sha"] != head:
        return "wait", "the PR changed while the gate was reading it; the next pass decides"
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

    skip_hw = LABEL_NO_HW in labs and is_writer(last_label_actor(events, LABEL_NO_HW))
    if not fork and not skip_hw:
        hw = hardware_state(n)
        need = tested_playbooks(paths)
        if hw is None and (is_agent or need):
            if need:
                return "wait", start_hardware(pr, need)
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
    return {"number": n, "title": pr["title"], "body": (pr.get("body") or "")[:12000], "author": login_of(pr),
            "head_sha": pr["head"]["sha"], "head_ref": pr["head"]["ref"], "url": pr["html_url"],
            "is_agent_pr": pr["head"]["ref"].startswith(BRANCH_PREFIX) and login_of(pr) == BOT,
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
        # One PR's API error must not stop the sweep for the others.
        try:
            verdict, reason = assess(pr)
        except Exception as exc:  # noqa: BLE001
            verdict, reason = "wait", f"could not assess: {type(exc).__name__}: {str(exc)[:200]}"
        if verdict == "ready" and off:
            verdict, reason = "hold", "ready, but automatic merging is switched off (AGENT_AUTOMERGE=off)"
        rows.append((n, verdict, reason))
        try:
            if verdict != "skip" or find_comment(n, GATE_MARKER):
                post_status(n, {"ready": "ready for final approval", "wait": "waiting", "hold": "needs a maintainer",
                                "skip": "not merging automatically"}[verdict], reason)
            if verdict == "ready" and len(ready) < MATRIX_LIMIT:
                d = args.out / str(n)
                d.mkdir(parents=True, exist_ok=True)
                (d / "pr.json").write_text(json.dumps(bundle(pr), indent=2, ensure_ascii=False), encoding="utf-8")
                ready.append(n)
        except Exception as exc:  # noqa: BLE001
            log(f"#{n}: {type(exc).__name__}: {str(exc)[:200]}")
            rows[-1] = (n, "wait", f"could not post or bundle: {str(exc)[:150]}")
    write_output("matrix", json.dumps(ready))
    write_output("count", str(len(ready)))
    summary("## Agent merge gate\n\n| PR | State | Why |\n|---|---|---|\n"
            + "\n".join(f"| #{n} | {v} | {r} |" for n, v, r in rows))
    log(f"ready for final approval: {ready}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
