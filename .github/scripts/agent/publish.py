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
import base64
import json
import os
import re
import subprocess
from pathlib import Path

from common import (BRANCH_PREFIX, reads_like_security, FIX_MARKER, ISSUE_CHECK_MARKER, LABEL_AUTHORED, LABEL_DECLINED, LABEL_ELIGIBLE,
                    LABEL_FIX, LABEL_NEEDS_HUMAN, LABEL_NO_HW, REPO, ROOT, find_comment, gh, is_writer, issue_events,
                    labels_of, last_label_event, log, marker_line, neutralize, paginate, playbooks_requiring, run_url,
                    strip_attribution, summary, token, upsert_comment, var)

TOOLING_WORKFLOWS = ("validate-playbooks.yml", "check-website.yml", "test-playbooks.yml")
HARDWARE_WORKFLOW = "test-playbooks-orchestrai.yml"
MAX_DEVICES = 4
MAX_UNFINISHED = 2   # unfinished agent runs on one issue before it waits for a maintainer
CLOSING = re.compile(r"(?i)\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(\s*:\s+|\s+)"
                     r"((?:[\w.-]+/[\w.-]+)?#\d+|https?://github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)/\d+)")


def defuse(text: str) -> str:
    """Model text must not close other issues on merge: "fixes #12" becomes "fixes `#12`"."""
    return CLOSING.sub(r"\1\2`\3`", text)


def sh(*cmd: str, env: dict | None = None) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True, env=env).stdout.strip()


def push(*args: str) -> None:
    """git push with the token passed through the environment for this one command only:
    the checkout keeps no credentials, so nothing run on the patched tree can push."""
    auth = base64.b64encode(f"x-access-token:{token()}".encode()).decode()
    env = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
           "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {auth}"}
    sh("git", "push", *args, env=env)


def comment(n: int, body: str, dry: bool, attempts: int = 0) -> None:
    """The fix agent's one sticky comment on an issue, edited on later attempts."""
    count = f" attempts={attempts}" if attempts else ""
    body = f"{body}\n\n<sub>Automated fix agent. [Run log]({run_url()}).</sub>\n{FIX_MARKER}{count} -->"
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
        if v.get("config_error"):
            body = ("### Independent check: did not run\n\nThe checker is not configured: "
                    f"{neutralize(str(v['error']), 300).rstrip('.')}. A maintainer needs to fix the repository settings "
                    "(see `.github/agent/README.md`).")
        else:
            body = (f"### Independent check: did not run\n\nThe checker ({model}) did not answer, and this issue "
                    "is not picked up again on its own, so a maintainer should look.")
        # No second opinion: treat it like a disagreement, so the issue goes to a maintainer.
        disagree = True
    else:
        disagree = not v.get("agree")
        head = "disagrees, a maintainer should look" if disagree else "agrees"
        body = (f"### Independent check: {head}\n\n{neutralize(v.get('assessment', ''), 3000)}"
                + (f"\n\n**Suggested next step:** {neutralize(v.get('recommended', ''), 600)}" if v.get("recommended") else ""))
    if not v.get("error"):
        body += f"\n\n<sub>Checked by {model}, a different model from the fix agent.</sub>"
    body += f"\n{ISSUE_CHECK_MARKER} -->"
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
    """Playbooks with hardware tests, and the devices to run them on.

    Every tested playbook gets at least one device it declares, even past MAX_DEVICES, so
    none is reported tested while running nowhere. Then, while there is room: any device the
    agent named from the issue (a CI failure there), and per OS one APU and one Radeon GPU
    in pr_devices order.
    """
    apus, radeons = pr_devices()
    tested, declared_by = [], {}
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
        if declared:
            tested.append(pb)
            declared_by[pb] = declared
    picks = {}
    for pb, declared in declared_by.items():
        picks[pb] = []
        for os_name in sorted({o for o, _ in declared}):
            for family in (apus, radeons):
                pick = next((d for d in family if (os_name, d) in declared), None)
                if pick and pick not in picks[pb]:
                    picks[pb].append(pick)
        picks[pb] += sorted({d for _, d in declared} - set(picks[pb]))
    devices: list[str] = []
    for pb in tested:
        if not {d for _, d in declared_by[pb]} & set(devices):
            devices.append(picks[pb][0])
    every = {d for declared in declared_by.values() for _, d in declared}
    for d in [w for w in wanted if w in every] + [d for pb in tested for d in picks[pb]]:
        if len(devices) >= MAX_DEVICES:
            break
        if d not in devices:
            devices.append(d)
    return tested, devices


def security_report(n: int, outcome: dict, writer_asked: bool = False) -> bool:
    """The agent flagged it, or the issue reads like a security report. The text check runs on
    the issue read fresh from the API, so a model cannot talk its way into a public fix. A
    writer who asked for a fix with agent-fix overrides the text check, not the agent's flag."""
    if outcome.get("security_report") is True:
        return True
    if outcome.get("sealed") and not writer_asked:
        return True
    if writer_asked:
        return False
    issue = gh("GET", f"/repos/{REPO}/issues/{n}")
    return reads_like_security(issue)


def issue_text_time(n: int, issue: dict) -> str:
    """When the issue's title or body last changed. REST updated_at moves on every label and
    comment, so ask GraphQL for lastEditedAt; if that fails, assume it changed just now."""
    owner, name = REPO.split("/")
    q = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n)"
         "{createdAt lastEditedAt}}}")
    try:
        got = gh("POST", "/graphql", {"query": q, "variables": {"o": owner, "r": name, "n": n}})
        node = got["data"]["repository"]["issue"]
        return node.get("lastEditedAt") or node["createdAt"]
    except (RuntimeError, KeyError, TypeError):
        return "9999"


def trust(n: int, agent_input: dict | None = None) -> tuple[bool, bool]:
    """(trusted, writer_asked), read fresh from the API before the agent-fix label is removed.

    writer_asked: agent-fix is on the issue now and a writer (or this automation) added it.
    trusted: the agent only read text from writers, or a writer asked for a fix after the
    last text from anyone else. The fix agent reads the issue and its comments, so an
    outsider's comment on a maintainer's issue counts as outside input too.

    agent_input is the issue.json the agent read: a comment deleted since still counts, and so
    does a title an outsider changed (renamed events)."""
    issue = gh("GET", f"/repos/{REPO}/issues/{n}")
    every = issue_events(n)
    if every is None:
        return False, False
    events = [e for e in every if e.get("event") in ("labeled", "unlabeled")]
    added = last_label_event(events, LABEL_FIX)
    writer_asked = (LABEL_FIX in labels_of(issue) and bool(added) and added.get("event") == "labeled"
                    and is_writer((added.get("actor") or {}).get("login")))
    outside = [] if is_writer((issue.get("user") or {}).get("login")) else [issue_text_time(n, issue)]
    for c in paginate(f"/repos/{REPO}/issues/{n}/comments", limit=3000):
        if not is_writer((c.get("user") or {}).get("login")):
            outside.append(c.get("updated_at") or c["created_at"])
    for e in every:
        if e.get("event") == "renamed" and not is_writer((e.get("actor") or {}).get("login")):
            outside.append(e["created_at"])
    for c in (agent_input or {}).get("comments") or []:
        if not is_writer(c.get("author")):
            outside.append(c.get("created_at") or "9999")
    if agent_input and not is_writer(agent_input.get("author")):
        outside.append(issue_text_time(n, issue))
    if not outside:
        return True, writer_asked
    return bool(writer_asked and added["created_at"] >= max(outside)), writer_asked


def pr_body(n: int, outcome: dict, verdict: dict, tested: list[str], devices: list[str], base: str,
            trusted: bool = True, head: str = "", run_hw: bool = True) -> str:
    lines = [
        neutralize(defuse(strip_attribution(str(outcome.get("summary") or ""))).strip(), 6000),
        "",
        f"Fixes #{n}",
        "",
        "### Automated checks before this PR opened",
        f"- Files: {', '.join(f'`{f}`' for f in verdict['files'])}",
        f"- Changed lines: {verdict['changed_lines']}",
    ]
    if not trusted:
        lines.append("- Source: an issue from outside the maintainers, with no maintainer request for a fix. "
                     "**A maintainer merges this PR**; it does not merge automatically.")
    if verdict["status"] == "eligible":
        lines.append("- Patch checks: passed. Merges automatically only after the security check, the review, "
                     "every required and hardware check, and a final approver agent all pass.")
    else:
        lines.append("- Patch checks: **needs a maintainer**. This PR will not merge automatically:")
        lines += [f"  - {neutralize(h, 300)}" for h in verdict["human"]]
    if tested and not run_hw:
        why = "the patch checks flagged it" if verdict["status"] != "eligible" else \
            "the issue includes text from people without write access"
        lines.append(f"- Hardware tests for {', '.join(tested)} were **not started**, because {why}. "
                     "A maintainer starts them after reading the change.")
    elif tested:
        lines.append(f"- Hardware tests dispatched for {', '.join(tested)} on {', '.join(devices)}.")
    else:
        lines.append("- No hardware tests cover the changed playbooks.")
    if outcome.get("notes"):
        lines += ["", "### Notes from the fix agent", neutralize(defuse(strip_attribution(str(outcome["notes"]))), 2000)]
    lines += ["", f"<sub>Opened by the automated fix agent. [Run log]({run_url()}).</sub>",
              f"{FIX_MARKER} issue={n} base={base} head={head} -->"]
    return "\n".join(lines)


def publish(results: Path, dry: bool) -> None:
    issue = json.loads((results / "issue.json").read_text(encoding="utf-8"))
    n = int(issue["number"])
    try:
        outcome = json.loads((results / "outcome.json").read_text(encoding="utf-8"))
        if not isinstance(outcome, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        # Count unfinished attempts so an issue that always times out is not re-run every night.
        m = re.search(r"\battempts=(\d+)", marker_line(find_comment(n, FIX_MARKER) or ""))
        tries = (int(m.group(1)) if m else 0) + 1
        if tries >= MAX_UNFINISHED:
            comment(n, f"### Automated fix agent: attempt did not finish\n\nThe agent run ended without a result "
                       f"{tries} times (see the run log). A maintainer needs to look; the agent stops here.", dry, tries)
            add_labels(n, [LABEL_NEEDS_HUMAN], dry)
        else:
            comment(n, "### Automated fix agent: attempt did not finish\n\nThe agent run ended without a result "
                       "(see the run log). The next run tries again.", dry, tries)
        summary(f"- #{n}: the agent produced no readable outcome (attempt {tries}).")
        return
    kind = outcome.get("outcome")
    if kind not in ("fix", "needs_info", "decline"):
        kind = "decline"
    # Who asked, before the one-shot agent-fix label is removed below.
    trusted, writer_asked = trust(n, issue)
    # agent-fix is a one-shot request: once there is an outcome, it has been answered.
    if not dry:
        gh("DELETE", f"/repos/{REPO}/issues/{n}/labels/{LABEL_FIX}", ok404=True)
    if security_report(n, outcome, writer_asked):
        # Never a public fix, question or explanation: point to the private route and stop.
        comment(n, "### Automated fix agent: possible security report\n\nThis may describe a security problem, so "
                   "the automation will not work on it in public. If it is one, please report it privately as "
                   f"described in the [security policy](https://github.com/{REPO}/security/policy). A maintainer "
                   "has been notified.", dry)
        add_labels(n, [LABEL_NEEDS_HUMAN], dry)
        summary(f"- #{n}: possible security report; flagged for a maintainer, nothing published.")
        return
    if outcome.get("sealed"):
        # A maintainer asked for a fix, but the job withheld the result because the issue reads like
        # a security report (the patch never left the runner). It has to be done by hand.
        comment(n, "### Automated fix agent: result withheld\n\nThe issue text reads like a security report, so "
                   "the automated attempt was not kept. A maintainer has to make this change by hand.", dry)
        add_labels(n, [LABEL_NEEDS_HUMAN], dry)
        summary(f"- #{n}: result withheld (security-looking issue); flagged for a maintainer.")
        return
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
    title = re.sub(r"\s+", " ", strip_attribution(defuse(str(outcome.get("pr_title") or ""))) or issue["title"]).strip()[:100]
    # No AI attribution trailer: the agent-authored label records where the PR came from.
    sh("git", "-c", "user.name=github-actions[bot]",
       "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
       "commit", "-q", "-m", f"{title}\n\nFixes #{n}")
    head = sh("git", "rev-parse", "HEAD")
    # Shared dependency steps count for every playbook that @requires them.
    affected = sorted(set(verdict["playbooks"]) | set(playbooks_requiring(verdict["files"])))
    tested, devices = hardware_plan(affected, [str(d) for d in (outcome.get("verify_devices") or [])])
    # Lab machines run only patches that passed every deterministic check: a flagged one
    # (sudo, a new download source, a changed test command) waits for a maintainer first.
    run_hw = verdict["status"] == "eligible" and trusted
    # An outsider's issue must not reach main with no person involved (the agents read their text).
    body = pr_body(n, outcome, verdict, tested, devices, base, trusted, head, run_hw)
    if dry:
        log(f"[dry-run] would push {branch} @ {head} and open PR '{title}'\n{body}")
        return

    # Never rewrite the head of an open PR (an overlapping run for the same issue).
    owner = REPO.split("/")[0]
    if gh("GET", f"/repos/{REPO}/pulls?head={owner}:{branch}&state=open"):
        summary(f"- #{n}: a PR from `{branch}` is already open; not pushing again.")
        return
    push("-q", "--force", "origin", f"HEAD:refs/heads/{branch}")
    try:
        pr = gh("POST", f"/repos/{REPO}/pulls", {"title": title, "head": branch, "base": "main", "body": body,
                                                 "maintainer_can_modify": True})
    except RuntimeError:
        # Another run may have opened a PR from this branch meanwhile; never delete that one.
        if not gh("GET", f"/repos/{REPO}/pulls?head={owner}:{branch}&state=open"):
            gh("DELETE", f"/repos/{REPO}/git/refs/heads/{branch}", ok404=True)
        raise
    pn = pr["number"]
    # Labels first: the merge gate treats a bot PR without them as held.
    labels = [LABEL_AUTHORED, LABEL_ELIGIBLE if verdict["status"] == "eligible" and trusted else LABEL_NEEDS_HUMAN]
    if not tested:
        labels.append(LABEL_NO_HW)
    if not best_effort("labelling the PR", add_labels, pn, labels, dry):
        best_effort("labelling the PR needs-human", add_labels, pn, [LABEL_NEEDS_HUMAN], dry)
    for stale in (LABEL_DECLINED, "status::needs-info"):
        path = f"/repos/{REPO}/issues/{n}/labels/{stale.replace(':', '%3A')}"
        best_effort("removing a stale label", lambda p=path: gh("DELETE", p, ok404=True))

    for wf in TOOLING_WORKFLOWS:
        best_effort(f"dispatching {wf}", dispatch, wf, branch, {}, dry)
    if tested and run_hw and not best_effort(f"dispatching {HARDWARE_WORKFLOW}", dispatch, HARDWARE_WORKFLOW, branch,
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
