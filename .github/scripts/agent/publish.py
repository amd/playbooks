# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Act on one fix-agent result: open a PR, ask for information, or record a decline.

Runs on a GitHub-hosted runner with a write token and no LLM key, from a checkout
of main. Reads agent-results/<n>/{issue.json, outcome.json, patch.diff, verdict.json, base_sha}.

For a fix that passed verify_patch.py it pushes agent/issue-<n>, opens a PR that
closes the issue, then dispatches the checks a PR opened by GITHUB_TOKEN does not
start on its own: the three required tooling checks, the hardware tests on one APU
and one Radeon GPU per OS the playbook declares, and the reviewer model.

    publish.py --results agent-results/<n> [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from common import (BRANCH_PREFIX, FIX_MARKER, ISSUE_CHECK_MARKER, LABEL_AUTHORED, LABEL_DECLINED, LABEL_ELIGIBLE,
                    LABEL_FIX, LABEL_NEEDS_HUMAN, LABEL_NO_HW, REPO, ROOT, gh, log, neutralize, run_url, summary, upsert_comment,
                    var)

TOOLING_WORKFLOWS = ("validate-playbooks.yml", "check-website.yml", "test-playbooks.yml")
HARDWARE_WORKFLOW = "test-playbooks-orchestrai.yml"
MAX_DEVICES = 4


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def comment(n: int, body: str, dry: bool) -> None:
    """The fix agent's one sticky comment on an issue, edited on later attempts."""
    body = f"{body}\n\n<sub>Automated fix agent. [Run log]({run_url()}).</sub>\n{FIX_MARKER} -->"
    if dry:
        log(f"[dry-run] comment on #{n}:\n{body}")
    else:
        upsert_comment(n, FIX_MARKER, body)


def post_issue_check(n: int, results: Path, dry: bool) -> bool:
    """Post the independent second opinion; True when it disagrees with the fix agent."""
    try:
        v = json.loads((results / "issue-check.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if v.get("skipped"):
        return False
    model = neutralize(v.get("model", ""), 60)
    if v.get("error"):
        body = f"### Independent check: did not run\n\nThe checker ({model}) did not answer; the next run tries again."
        disagree = False
    else:
        disagree = not v.get("agree")
        head = "disagrees, a maintainer should look" if disagree else "agrees"
        body = (f"### Independent check: {head}\n\n{neutralize(v.get('assessment', ''), 3000)}"
                + (f"\n\n**Suggested next step:** {neutralize(v.get('recommended', ''), 600)}" if v.get("recommended") else ""))
    body += f"\n\n<sub>Checked by {model}, a different model from the fix agent.</sub>\n{ISSUE_CHECK_MARKER} -->"
    if dry:
        log(f"[dry-run] issue check on #{n}:\n{body}")
    else:
        upsert_comment(n, ISSUE_CHECK_MARKER, body)
    return disagree


def add_labels(n: int, labels: list[str], dry: bool) -> None:
    if labels and not dry:
        gh("POST", f"/repos/{REPO}/issues/{n}/labels", {"labels": labels})


def best_effort(what: str, fn, *args) -> bool:
    """Run a follow-up step after the PR exists; log a failure instead of stopping the rest."""
    try:
        fn(*args)
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"::warning::{what} failed: {str(exc)[:300]}")
        return False


def dispatch(workflow: str, ref: str, inputs: dict, dry: bool) -> None:
    if dry:
        log(f"[dry-run] dispatch {workflow} @ {ref} {inputs}")
        return
    gh("POST", f"/repos/{REPO}/actions/workflows/{workflow}/dispatches", {"ref": ref, "inputs": inputs})


def pr_devices() -> tuple[list[str], list[str]]:
    """The APU and Radeon device order a PR run uses (orchestrai-config.yml pr_devices)."""
    text = (ROOT / ".github/orchestrai-config.yml").read_text(encoding="utf-8")
    def grab(key: str) -> list[str]:
        m = re.search(rf"^\s+{key}:\s*\[([^\]]*)\]", text, re.M)
        return [d.strip() for d in m.group(1).split(",") if d.strip()] if m else []
    return grab("ryzen_apu"), grab("radeon")


def hardware_plan(playbooks: list[str], wanted: list[str]) -> tuple[list[str], list[str]]:
    """Playbooks with hardware tests, and at most MAX_DEVICES devices to run them on.

    Per OS each playbook declares, one APU and one Radeon GPU in pr_devices order,
    plus any device the agent named from the issue (a CI failure on that device).
    """
    apus, radeons = pr_devices()
    tested, devices = [], []
    for pb in playbooks:
        r = subprocess.run(["python3", ".github/scripts/build_test_matrix.py", "--mode", "playbook",
                            "--playbook-id", pb, "--keys"], cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0:
            continue
        try:
            keys = json.loads(r.stdout)
        except json.JSONDecodeError:
            continue
        declared = {(k[2], k[3]) for k in keys if not k[0]}
        if not declared:
            continue
        tested.append(pb)
        for d in wanted:
            if any(dev == d for _, dev in declared) and d not in devices:
                devices.append(d)
        for os_name in sorted({o for o, _ in declared}):
            for family in (apus, radeons):
                pick = next((d for d in family if (os_name, d) in declared), None)
                if pick and pick not in devices:
                    devices.append(pick)
    return tested, devices[:MAX_DEVICES]


def pr_body(n: int, outcome: dict, verdict: dict, tested: list[str], devices: list[str], base: str) -> str:
    lines = [
        neutralize(str(outcome.get("summary") or "").strip(), 6000),
        "",
        f"Fixes #{n}",
        "",
        "### Automated checks before this PR opened",
        f"- Files: {', '.join(f'`{f}`' for f in verdict['files'])}",
        f"- Changed lines: {verdict['changed_lines']}",
    ]
    if verdict["status"] == "eligible":
        lines.append("- Patch checks: passed. Merges automatically only after the security check, the review, "
                     "every required and hardware check, and a final approver agent all pass.")
    else:
        lines.append("- Patch checks: **needs a maintainer**. This PR will not merge automatically:")
        lines += [f"  - {neutralize(h, 300)}" for h in verdict["human"]]
    if tested:
        lines.append(f"- Hardware tests dispatched for {', '.join(tested)} on {', '.join(devices)}.")
    else:
        lines.append("- No hardware tests cover the changed playbooks.")
    if outcome.get("notes"):
        lines += ["", "### Notes from the fix agent", neutralize(str(outcome["notes"]), 2000)]
    lines += ["", f"<sub>Opened by the automated fix agent. [Run log]({run_url()}).</sub>",
              f"{FIX_MARKER} issue={n} base={base} -->"]
    return "\n".join(lines)


def publish(results: Path, dry: bool) -> None:
    issue = json.loads((results / "issue.json").read_text(encoding="utf-8"))
    n = int(issue["number"])
    try:
        outcome = json.loads((results / "outcome.json").read_text(encoding="utf-8"))
        if not isinstance(outcome, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        comment(n, "### Automated fix agent: attempt did not finish\n\nThe agent run ended without a result "
                   "(see the run log). The next run tries again.", dry)
        summary(f"- #{n}: the agent produced no readable outcome.")
        return
    kind = outcome.get("outcome")
    if kind not in ("fix", "needs_info", "decline"):
        kind = "decline"
    # agent-fix is a one-shot request: once there is an outcome, it has been answered.
    if not dry:
        gh("DELETE", f"/repos/{REPO}/issues/{n}/labels/{LABEL_FIX}", ok404=True)
    disagree = post_issue_check(n, results, dry) if kind != "fix" else False
    if kind == "needs_info":
        qs = [neutralize(str(q), 500) for q in (outcome.get("questions") or [])][:5]
        comment(n, "### Automated fix agent: more information needed\n\nThanks for the report. To work on this we "
                   "need a bit more information:\n\n" + "\n".join(f"- {q}" for q in qs)
                   + "\n\nReplying here puts the issue back in the queue.", dry)
        add_labels(n, [LABEL_NEEDS_HUMAN] if disagree else ["status::needs-info"], dry)
        summary(f"- #{n}: asked for more information{' (checker disagrees)' if disagree else ''}.")
        return
    if kind != "fix":
        reason = neutralize(str(outcome.get("reason") or outcome.get("summary") or "no reason given"), 1500)
        comment(n, f"### Automated fix agent: not attempted\n\n{reason}\n\n"
                   f"A new comment, or removing the `{LABEL_DECLINED}` label, puts the issue back in the queue.", dry)
        add_labels(n, [LABEL_NEEDS_HUMAN] if disagree else [LABEL_DECLINED], dry)
        summary(f"- #{n}: declined{' (checker disagrees)' if disagree else ''} ({reason[:120]}).")
        return

    verdict = json.loads((results / "verdict.json").read_text(encoding="utf-8"))
    if verdict["status"] == "reject":
        reasons = "\n".join(f"- {neutralize(r, 300)}" for r in verdict["reasons"])
        comment(n, f"### Automated fix agent: fix stopped by safety checks\n\nA fix was drafted but the patch "
                   f"checks stopped it before a PR was opened:\n\n{reasons}\n\n"
                   f"A new comment, or removing the `{LABEL_DECLINED}` label, puts the issue back in the queue.", dry)
        add_labels(n, [LABEL_DECLINED], dry)
        summary(f"- #{n}: fix rejected by safety checks.")
        return

    base = (results / "base_sha").read_text().strip()
    branch = f"{BRANCH_PREFIX}{n}"
    sh("git", "checkout", "-q", "-B", branch, base)
    sh("git", "apply", "--index", "--whitespace=nowarn", str((results / "patch.diff").resolve()))
    title = re.sub(r"\s+", " ", str(outcome.get("pr_title") or issue["title"])).strip()[:100]
    # No AI attribution trailer: the agent-authored label records where the PR came from.
    sh("git", "-c", "user.name=github-actions[bot]",
       "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
       "commit", "-q", "-m", f"{title}\n\nFixes #{n}")
    head = sh("git", "rev-parse", "HEAD")
    tested, devices = hardware_plan(verdict["playbooks"], [str(d) for d in (outcome.get("verify_devices") or [])])
    body = pr_body(n, outcome, verdict, tested, devices, base)
    if dry:
        log(f"[dry-run] would push {branch} @ {head} and open PR '{title}'\n{body}")
        return

    # Never rewrite the head of an open PR (an overlapping run for the same issue).
    owner = REPO.split("/")[0]
    if gh("GET", f"/repos/{REPO}/pulls?head={owner}:{branch}&state=open"):
        summary(f"- #{n}: a PR from `{branch}` is already open; not pushing again.")
        return
    sh("git", "push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}")
    try:
        pr = gh("POST", f"/repos/{REPO}/pulls", {"title": title, "head": branch, "base": "main", "body": body,
                                                 "maintainer_can_modify": True})
    except RuntimeError:
        gh("DELETE", f"/repos/{REPO}/git/refs/heads/{branch}", ok404=True)
        raise
    pn = pr["number"]
    # Labels first: the merge gate treats a bot PR without them as held.
    labels = [LABEL_AUTHORED, LABEL_ELIGIBLE if verdict["status"] == "eligible" else LABEL_NEEDS_HUMAN]
    if not tested:
        labels.append(LABEL_NO_HW)
    if not best_effort("labelling the PR", add_labels, pn, labels, dry):
        best_effort("labelling the PR needs-human", add_labels, pn, [LABEL_NEEDS_HUMAN], dry)
    for stale in (LABEL_DECLINED, "status::needs-info"):
        path = f"/repos/{REPO}/issues/{n}/labels/{stale.replace(':', '%3A')}"
        best_effort("removing a stale label", lambda p=path: gh("DELETE", p, ok404=True))

    for wf in TOOLING_WORKFLOWS:
        best_effort(f"dispatching {wf}", dispatch, wf, branch, {}, dry)
    if tested and not best_effort(f"dispatching {HARDWARE_WORKFLOW}", dispatch, HARDWARE_WORKFLOW, branch,
                                  {"playbook_id": ",".join(tested), "device": ",".join(devices),
                                   "platform": "all", "playbook_ref": head}, dry):
        best_effort("labelling the PR needs-human", add_labels, pn, [LABEL_NEEDS_HUMAN], dry)
    best_effort("dispatching agent-pr.yml", dispatch, "agent-pr.yml", "main", {"pr": str(pn)}, dry)
    comment(n, f"### Automated fix agent: PR opened\n\n{pr['html_url']} proposes a fix. It gets a security "
               "check and a review from two other agents, the required and hardware checks, and a final approver "
               "before anything merges.", dry)
    summary(f"- #{n}: opened {pr['html_url']} ({verdict['status']}).")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    publish(args.results, args.dry_run or var("AGENT_DRY_RUN") == "true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
