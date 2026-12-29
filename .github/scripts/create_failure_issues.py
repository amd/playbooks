#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""
Create GitHub issues for playbooks that failed in the nightly OrchestrAI run.

test-playbooks-orchestrai.yml runs this after its batch jobs, on the scheduled
run of main only. It reads every batch.json the batch jobs uploaded
(orchestrai_batch_verdict.py) and, for each playbook that failed on one or
more systems (device and OS, in any locale):

1. Builds a stable title, ``[CI] <playbook> failed``. One issue covers every
   system and locale the playbook failed on: a break that hits all devices
   (an upstream package, a model download) is one issue, not one per device.
2. Looks for an open issue with exactly that title and the ``ci-test-failure``
   label. If there is one, it comments with the systems that failed this run
   instead of opening another, so nightly failures do not pile up.
3. Otherwise opens an issue listing each failed system with its result, test
   counts, the OrchestrAI and ReportPortal results, and the command that runs
   the playbook again there.

Only test failures open issues. A playbook the machine or pipeline never let
finish (NOT_RUN, INTERRUPTED: orchestrai_verdict.INFRA_STATUSES) is an
infrastructure problem, one whose result could not be read (REPORTING_ERROR) is
not known to have failed, and a localized playbook that ran exactly its English
version's tests (``covered_by``) is reported through the English issue.

The script calls the GitHub REST API with ``urllib``; ``GITHUB_TOKEN`` must be
set unless ``--dry-run`` is given.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional


ISSUE_LABEL = "ci-test-failure"
TITLE_PREFIX = "[CI]"
GITHUB_API = "https://api.github.com"
WORKFLOW_FILE = "test-playbooks-orchestrai.yml"

# Outcomes that open no issue: a pass, a playbook that never got to finish
# (orchestrai_verdict.INFRA_STATUSES), or a result that could not be read.
NOT_A_TEST_FAILURE = frozenset({"PASSED", "NOT_RUN", "INTERRUPTED", "REPORTING_ERROR"})


def build_title(playbook_id: str) -> str:
    """The canonical title, stable so the dedupe lookup always finds it:

        [CI] <playbook_id> failed
    """
    return f"{TITLE_PREFIX} {playbook_id} failed"



def _api_request(
    method: str,
    url: str,
    token: str,
    body: Optional[dict] = None,
) -> tuple[int, Any]:
    """Perform an authenticated GitHub REST request.

    Returns ``(status_code, parsed_json_or_text)``.  Network/HTTP errors
    above 500 are raised; 4xx errors are returned to the caller so callers
    can decide what to do (e.g. 404s during dedupe lookups).
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "playbooks-ci-failure-reporter",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            payload = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(payload) if payload else None
            except json.JSONDecodeError:
                return resp.status, payload
    except urllib.error.HTTPError as e:
        payload = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            parsed = payload
        if e.code >= 500:
            sys.stderr.write(f"GitHub API {method} {url} -> {e.code}: {parsed}\n")
            raise
        return e.code, parsed


def find_existing_issue(repo: str, token: str, title: str) -> Optional[dict]:
    """Return the open issue matching ``title`` exactly, or None.

    GitHub's search API is tokenized, so we list all open issues carrying the
    automation label and compare titles client-side. The label keeps the
    candidate list bounded.
    """
    page = 1
    while True:
        url = (
            f"{GITHUB_API}/repos/{repo}/issues"
            f"?state=open&labels={urllib.parse.quote(ISSUE_LABEL)}"
            f"&per_page=100&page={page}"
        )
        status, body = _api_request("GET", url, token)
        if status != 200 or not isinstance(body, list):
            sys.stderr.write(
                f"Could not list issues (status={status}): {body!r}\n"
            )
            return None

        for issue in body:
            # /issues returns PRs too; skip them.
            if issue.get("pull_request"):
                continue
            if issue.get("title") == title:
                return issue

        if len(body) < 100:
            return None
        page += 1


def create_issue(
    repo: str, token: str, title: str, body: str, labels: list[str]
) -> Optional[dict]:
    url = f"{GITHUB_API}/repos/{repo}/issues"
    status, payload = _api_request(
        "POST",
        url,
        token,
        body={"title": title, "body": body, "labels": labels},
    )
    if status not in (200, 201):
        sys.stderr.write(
            f"Failed to create issue '{title}' (status={status}): {payload!r}\n"
        )
        return None
    return payload if isinstance(payload, dict) else None


def comment_on_issue(
    repo: str, token: str, issue_number: int, body: str
) -> bool:
    url = f"{GITHUB_API}/repos/{repo}/issues/{issue_number}/comments"
    status, payload = _api_request("POST", url, token, body={"body": body})
    if status not in (200, 201):
        sys.stderr.write(
            f"Failed to comment on issue #{issue_number} (status={status}): {payload!r}\n"
        )
        return False
    return True




def render_dispatch_command(repo: str, row: dict) -> str:
    """The command that runs this playbook again on the same device and OS."""
    command = (f"gh workflow run {WORKFLOW_FILE} --repo {repo} "
               f"-f playbook_id={row['playbook_id']} -f device={row['arch']} "
               f"-f platform={row['platform']}")
    if row.get("locale"):
        command += f" -f locale={row['locale']}"
    return command


def failed_rows(results_root: Path) -> list[dict]:
    """The test failures in every batch.json under results_root, each with the
    playbook's counts from the summary.json next to it when there is one."""
    rows = []
    for batch in sorted(results_root.rglob("batch.json")):
        try:
            batch_rows = json.loads(batch.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"Skipping {batch}: {exc}\n")
            continue
        for row in batch_rows:
            if row.get("covered_by") or row.get("outcome") in NOT_A_TEST_FAILURE:
                continue
            try:
                summary = json.loads((batch.parent / row["playbook"] / "summary.json")
                                     .read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                summary = {}
            rows.append({**row, "summary": summary})
    return rows


def group_by_playbook(rows: list[dict]) -> dict[str, list[dict]]:
    """The failed rows of each playbook ID (all its locales), in the order they
    were read, so a break that hits every system becomes one issue."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["playbook_id"], []).append(row)
    return groups


def system_label(row: dict) -> str:
    """`halo (linux)`, with the locale in front for a localized playbook."""
    label = f"{row['arch']} ({row['platform']})"
    return f"{row['locale']}: {label}" if row.get("locale") else label


def render_systems(rows: list[dict]) -> list[str]:
    """A table of the systems a playbook failed on, one row each."""
    lines = ["| System | Result | Tests | Results |", "|---|---|---|---|"]
    for row in rows:
        summary = row.get("summary") or {}
        result = row["outcome"] + (f": {row['reason']}" if row.get("reason") else "")
        tests = (f"{summary.get('passed', 0)} passed, {summary.get('failed', 0)} failed, "
                 f"{summary.get('skipped', 0)} skipped" if summary.get("total_tests") else "")
        links = [f"[{name}]({url})" for name, url in
                 (("job", row.get("job_url")), ("OrchestrAI", row.get("test_url") or row.get("run_url")),
                  ("ReportPortal", row.get("rp_url"))) if url]
        required = " ✦" if row.get("required") else ""
        lines.append(f"| {system_label(row)}{required} | {result.replace('|', '/')} | "
                     f"{tests} | {' · '.join(links)} |")
    return lines


def render_body(playbook_id: str, rows: list[dict], repo: str, run_url: str,
                sha: str) -> str:
    """The markdown body of a new failure issue for one playbook."""
    count = f"{len(rows)} system{'s' if len(rows) != 1 else ''}"
    lines = [
        f"`{playbook_id}` failed in the nightly OrchestrAI run on {count}.",
        "",
        *render_systems(rows),
        "",
        f"- **Workflow run:** {run_url or 'n/a'}",
        f"- **Commit:** `{sha or 'unknown'}`",
    ]
    if any(row.get("required") for row in rows):
        lines.append("- ✦ **Required:** a pull request changing this playbook cannot pass "
                     "with this failure on that system")
    lines += [
        "",
        "Each test's output is in the OrchestrAI run and in ReportPortal.",
        "",
        "## Run it again",
        "",
        "```bash",
        *(render_dispatch_command(repo, row) for row in rows),
        "```",
        "",
        "Or comment on a pull request that fixes it: "
        f"`!orc {playbook_id} device=<device> platform=<platform>`",
        "",
        "---",
        "_Opened and deduplicated by `.github/scripts/create_failure_issues.py`: one issue "
        "per playbook, and each later failing run adds a comment listing the systems that "
        "failed. Close it once the failure is fixed; a later failure opens a new one._",
    ]
    return "\n".join(lines)


def render_comment(rows: list[dict], run_url: str, sha: str) -> str:
    """The follow-up comment when a playbook with an open issue fails again."""
    count = f"{len(rows)} system{'s' if len(rows) != 1 else ''}"
    return "\n".join([
        f"Failed again in a later nightly run, on {count}.",
        "",
        *render_systems(rows),
        "",
        f"- **Workflow run:** {run_url or 'n/a'}",
        f"- **Commit:** `{sha or 'unknown'}`",
    ])


def process_failures(*, repo: str, token: str, results_root: Path, run_url: str,
                     sha: str, dry_run: bool) -> int:
    """Open, or comment on, one issue for each failed playbook. Returns the count opened."""
    groups = group_by_playbook(failed_rows(results_root))
    if not groups:
        print(f"No failed playbooks in {results_root}.")
        return 0
    if not dry_run and not token:
        sys.stderr.write("Error: GITHUB_TOKEN is required to create issues. "
                         "Re-run with --dry-run to preview without writing.\n")
        sys.exit(2)

    created = 0
    for playbook_id, rows in groups.items():
        title = build_title(playbook_id)
        print(f"\n--- Failure: {title} on {', '.join(system_label(r) for r in rows)} ---")
        if dry_run:
            print("(dry-run) would create issue with body:\n")
            print(render_body(playbook_id, rows, repo, run_url, sha))
            continue

        existing = find_existing_issue(repo, token, title)
        if existing:
            print(f"Open issue already exists (#{existing.get('number')}): "
                  f"{existing.get('html_url')}. Adding a follow-up comment.")
            comment_on_issue(repo, token, int(existing["number"]),
                             render_comment(rows, run_url, sha))
            continue

        issue = create_issue(repo, token, title,
                             render_body(playbook_id, rows, repo, run_url, sha),
                             [ISSUE_LABEL, "bug"])
        if issue is not None:
            print(f"Created issue: {issue.get('html_url')}")
            created += 1
    return created


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, help="GitHub repo, e.g. owner/name")
    parser.add_argument("--results-dir", required=True, type=Path,
                        help="Directory holding the batch jobs' batch.json artifacts")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--sha", default="")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the issue bodies instead of calling the GitHub API")
    args = parser.parse_args()

    created = process_failures(repo=args.repo, token=os.environ.get("GITHUB_TOKEN", ""),
                               results_root=args.results_dir, run_url=args.run_url,
                               sha=args.sha, dry_run=args.dry_run)
    print(f"\nDone. Issues created: {created}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
