# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Shared helpers for the agent automation: GitHub REST calls and small utilities.

Only the standard library, so every job can run it without installing anything.
The GitHub token comes from GH_TOKEN (or GITHUB_TOKEN) in the environment; the
jobs that hold the LLM gateway key never set either.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
REPO = os.environ.get("GITHUB_REPOSITORY", "amd/playbooks")
ROOT = Path(__file__).resolve().parents[3]

# Labels the automation reads or writes. Kept in one place so the workflows,
# the scripts and the tests agree.
LABEL_AUTHORED = "agent-authored"
LABEL_FIX = "agent-fix"              # a maintainer asks for a fix attempt now
LABEL_SKIP = "agent-skip"            # never pick this issue
LABEL_DECLINED = "agent-declined"    # the agent looked and could not fix it
LABEL_NEEDS_HUMAN = "needs-human"    # the agents stop and wait for a maintainer
LABEL_ELIGIBLE = "agent-automerge-eligible"
LABEL_NO_HW = "agent-no-hw-tests"
LABEL_HOLD = "agent-hold"            # never merge this PR automatically
LABEL_MERGED = "agent-merged"
LABEL_REVIEW_SKIP = "agent-review-skip"

BRANCH_PREFIX = "agent/issue-"
BOT = "github-actions[bot]"
MAINTAINERS = ("OWNER", "MEMBER", "COLLABORATOR")   # author_association values of people with repo access
# Hidden markers on the automation's own comments. Model text is passed through
# neutralize(), which escapes "<!--", so a model cannot forge one.
FIX_MARKER = "<!-- agent-fix"
CHECK_MARKER = "<!-- agent-check"     # security check + review of a PR
GATE_MARKER = "<!-- agent-gate"       # merge gate and final approver
ISSUE_CHECK_MARKER = "<!-- agent-issue-check"
STATUS_CONTEXT = "agent/gate"         # commit status: pending / failure / success

# Paths whose changes always wait for a maintainer, whoever wrote them: the
# automation, CI and its configuration, and the instructions the agents follow.
MAINTAINER_ONLY = (".github/", ".claude/", "AGENTS.md", "CLAUDE.md", "REVIEW.md", "auto-translations/",
                   "website/", "LICENSE", "SECURITY.md")

# Checks an agent PR needs on its head commit before it may merge: the three
# branch-protection checks plus the hardware gate from the OrchestrAI workflow.
REQUIRED_CHECKS = (
    "Playbook Structure & Contract Validation",
    "Website Build Check",
    "Test Gate (Required Tests)",
)
HARDWARE_CHECK = "Test Gate (Required)"


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def token() -> str:
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not tok:
        raise SystemExit("GH_TOKEN is not set")
    return tok


def gh(method: str, path: str, body: dict | None = None, *, ok404: bool = False, raw: bool = False,
       accept: str = "application/vnd.github+json"):
    """One GitHub REST call. Retries on 5xx and secondary rate limits."""
    url = path if path.startswith("http") else f"{API}{path}"
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(5):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {token()}",
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "playbooks-agent",
            **({"Content-Type": "application/json"} if data else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                payload = resp.read()
                if raw:
                    return payload.decode("utf-8", errors="replace")
                return json.loads(payload) if payload else None
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and ok404:
                return None
            retry = exc.code >= 500 or (exc.code in (403, 429) and "rate limit" in exc.read().decode(errors="replace").lower())
            if retry and attempt < 4:
                time.sleep(5 * (attempt + 1))
                continue
            detail = ""
            try:
                detail = exc.read().decode(errors="replace")[:500]
            except Exception:
                pass
            raise RuntimeError(f"{method} {path} -> HTTP {exc.code} {detail}") from None
    raise RuntimeError(f"{method} {path} failed")


def paginate(path: str, limit: int = 1000) -> list:
    out: list = []
    sep = "&" if "?" in path else "?"
    page = 1
    while len(out) < limit:
        chunk = gh("GET", f"{path}{sep}per_page=100&page={page}")
        if not chunk:
            break
        out.extend(chunk)
        if len(chunk) < 100:
            break
        page += 1
    return out[:limit]


def labels_of(item: dict) -> set[str]:
    return {lab["name"] if isinstance(lab, dict) else lab for lab in item.get("labels", [])}


def write_output(name: str, value: str) -> None:
    """Set a step output (GITHUB_OUTPUT), or print it when run by hand."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            if "\n" in value:
                fh.write(f"{name}<<__EOF__\n{value}\n__EOF__\n")
            else:
                fh.write(f"{name}={value}\n")
    else:
        print(f"{name}={value}")


def summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)


def var(name: str, default: str = "") -> str:
    return (os.environ.get(name) or "").strip() or default


def diff_fingerprint(files: list[dict]) -> str:
    """Hash of a PR's change set from GET /pulls/N/files.

    Everything but the hunk headers counts: the hash stays the same when an
    update from main only shifts line numbers, and changes when the changed
    lines or the lines around them (where a change sits) change.
    """
    h = hashlib.sha256()
    for f in sorted(files, key=lambda x: x["filename"]):
        patch = f.get("patch")
        if patch is None:
            body = f"<no patch: {f.get('sha', '')}>"
        else:
            body = "\n".join(line for line in patch.splitlines() if not line.startswith("@@"))
        h.update(f["filename"].encode())
        h.update(b"\0" + f.get("status", "").encode())
        h.update(b"\0" + (f.get("previous_filename") or "").encode())
        h.update(b"\0" + body.encode())
        h.update(b"\n")
    return h.hexdigest()[:16]


def model_for(role: str) -> str:
    """Model for a role, from its repository variable (see .github/agent/roles.json)."""
    from models import resolve
    return resolve(role)


def marker_line(body: str) -> str:
    """The last line of a comment. This automation always ends its comments with
    its marker, and every piece of outside text before it is neutralized, so a
    marker anywhere else in a comment is never read."""
    return (body or "").rstrip().rsplit("\n", 1)[-1]


def own_comments(n: int, marker: str) -> list[dict]:
    """This automation's comments on issue/PR n whose marker line starts with `marker`, newest first."""
    return [c for c in reversed(paginate(f"/repos/{REPO}/issues/{n}/comments", limit=500))
            if c["user"]["login"] == BOT and marker_line(c.get("body") or "").startswith(marker)]


def upsert_comment(n: int, marker: str, body: str) -> None:
    """Create or edit this automation's comment that carries `marker` on issue/PR n.
    Edits the newest one, the same comment find_comment reads."""
    found = own_comments(n, marker)
    if found:
        gh("PATCH", f"/repos/{REPO}/issues/comments/{found[0]['id']}", {"body": body})
    else:
        gh("POST", f"/repos/{REPO}/issues/{n}/comments", {"body": body})


def find_comment(n: int, marker: str) -> str | None:
    found = own_comments(n, marker)
    return found[0]["body"] if found else None


def set_status(sha: str, state: str, description: str, url: str = "") -> None:
    """Commit status agent/gate. state: pending | success | failure | error."""
    body = {"state": state, "context": STATUS_CONTEXT, "description": description[:139]}
    if url:
        body["target_url"] = url
    gh("POST", f"/repos/{REPO}/statuses/{sha}", body)


def run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    rid = os.environ.get("GITHUB_RUN_ID")
    return f"{server}/{REPO}/actions/runs/{rid}" if rid else ""


_WRITERS: dict[str, bool] = {}


def is_writer(login: str | None) -> bool:
    """The bot itself, or a person with write, maintain or admin access. Fails closed."""
    if not login:
        return False
    if login == BOT:
        return True
    if login not in _WRITERS:
        try:
            p = gh("GET", f"/repos/{REPO}/collaborators/{urllib.parse.quote(login)}/permission")
            _WRITERS[login] = p.get("permission") in ("admin", "write") or \
                p.get("role_name") in ("admin", "maintain", "write")
        except RuntimeError:
            _WRITERS[login] = False
    return _WRITERS[login]


EVENT_LIMIT = 3000


def label_events(n: int) -> list[dict] | None:
    """Labeled and unlabeled events on an issue or PR, oldest first. None when the
    history is too long to read whole: callers treat that as "cannot tell" and hold."""
    events = paginate(f"/repos/{REPO}/issues/{n}/events", limit=EVENT_LIMIT)
    if len(events) >= EVENT_LIMIT:
        return None
    return [e for e in events if e.get("event") in ("labeled", "unlabeled")]


def last_label_event(events: list[dict] | None, label: str) -> dict | None:
    """The newest labeled or unlabeled event for a label, or None."""
    for e in reversed(events or []):
        if (e.get("label") or {}).get("name") == label:
            return e
    return None


def last_label_actor(events: list[dict] | None, label: str, event: str = "labeled") -> str | None:
    """Who most recently added (or removed) a label, or None."""
    for e in reversed(events or []):
        if e.get("event") == event and (e.get("label") or {}).get("name") == label:
            return (e.get("actor") or {}).get("login")
    return None


def removed_by_outsider(events: list[dict] | None, label: str) -> bool:
    """The label's newest event is a removal by someone without write access. Once a
    writer adds it back, or removes it themselves, this no longer holds the PR."""
    e = last_label_event(events, label)
    return bool(e and e.get("event") == "unlabeled" and not is_writer((e.get("actor") or {}).get("login")))


def maintainer_only(paths: list[str]) -> list[str]:
    return [p for p in paths if p.startswith(MAINTAINER_ONLY) or p in MAINTAINER_ONLY]


# AI attribution the repository does not allow (AGENTS.md): co-author trailers and "Generated with" lines.
# Anchored to the start of a line, so prose that mentions a tool ("a model generated
# with Claude was wrong") is not caught; only the trailer and footer forms are.
AI_NAMES = r"claude|anthropic|copilot|cursor|codex|openai|chatgpt|gpt-?\d|gemini|aider|devin|windsurf|codeium|amazon q"
ATTRIBUTION = re.compile(
    rf"^[ \t>*_-]*(?:co-authored-by:[^\n]{{0,200}}?(?:{AI_NAMES})"
    rf"|(?:\S{{1,4}}\s*)?generated (?:with|by|using) \[?(?:{AI_NAMES})\b)[^\n]*$",
    re.I | re.M)


def attribution_lines(text: str) -> list[str]:
    """AI attribution lines in a commit message or PR body. Each line is cut to 1000
    characters before matching, so a hostile message cannot make this slow."""
    out = []
    for line in (text or "").splitlines():
        m = ATTRIBUTION.match(line[:1000])
        if m:
            out.append(m.group(0).strip()[:120])
    return out


def strip_attribution(text: str) -> str:
    """Drop attribution lines from text this automation writes itself (PR titles and bodies)."""
    return "\n".join(line for line in (text or "").splitlines() if not ATTRIBUTION.match(line[:1000]))


def attribution_findings(n: int, body: str | None) -> list[str]:
    """AI attribution in a PR description or any of its commit messages. Read fresh on
    each pass, because editing either does not change the diff fingerprint."""
    out = [f"PR description: has AI attribution ({line})" for line in attribution_lines(body or "")]
    for c in paginate(f"/repos/{REPO}/pulls/{n}/commits", limit=250):
        for line in attribution_lines(c["commit"]["message"]):
            out.append(f"commit {c['sha'][:7]}: has AI attribution ({line}); the repository does not allow it "
                       "(AGENTS.md), so the commit message needs rewording")
    return out


MENTION = re.compile(r"(?<![\w`])@(?=[A-Za-z0-9])")


def neutralize(text: str, limit: int = 60000) -> str:
    """Make model text safe to post: no @-mentions, no hidden markers, bounded length."""
    text = text.replace("<!--", "&lt;!--")
    text = MENTION.sub("@​", text)
    if len(text) > limit:
        text = text[:limit] + "\n\n…(truncated)"
    return text
