# Agent automation: operator guide

Agents work every open issue and pull request in this repository. All model calls go through the AMD LLM gateway; no third-party AI service has access to the repository.

## What runs

| Workflow | When | What it does |
|---|---|---|
| `agent-fix.yml` | Nightly 07:00 UTC; on the `agent-fix` label; by hand | For **every** open issue it can act on, the fix agent (Claude Code, `AGENT_MODEL`) edits playbook content, asks for information or declines. A second model checks any decline or question. Deterministic patch checks (`verify_patch.py`) gate every fix, and a PR opens for each one that passes. Each issue gets one sticky comment saying what happened. |
| `agent-pr.yml` | When a PR opens or changes (through `agent-pr-trigger.yml`); hourly sweep; by hand | For **every** open PR, from people or the fix agent: a security check (`AGENT_SECURITY_MODEL`) and a review (`AGENT_REVIEW_MODEL`). Posts a sticky comment and the `agent/gate` commit status. On PRs from people it also leaves a GitHub review: approve, or request changes. |
| `agent-merge.yml` | Hourly; when CI finishes; after every check run | Deterministic gates on every open PR, then a final approver (`AGENT_APPROVER_MODEL`), then a merge. Each PR gets a sticky "Merge status" comment saying what it waits for. |
| `agent-canary.yml` | Weekly; by hand | Proves the runner installs Claude Code and that every model answers as the model requested. Opens `[agent] canary failing` when it doesn't. |
| `agent-models.yml` | Weekly (Saturdays 12:00 UTC); by hand | Lists the models on the gateway. When one is new, a current one is gone, or on the first run of the month, it evaluates the shortlisted models on this repository's own tasks (`.github/agent/model-evals/`, planted playbook bugs, real zh-CN sections) for every role. When a model wins by 10 points and at least two test items (or a role's variable is unset or its model is gone), the `[agent] model watch` issue gets `needs-human` and a comment with the `gh variable set` commands to run (not again on a run that repeats the newest recommendation). The report is kept in that issue. |

## When a PR merges automatically

All of these must hold:

0. The PR targets `main`, and either the automation opened it or someone with write access did. **A PR from anyone else is never merged automatically:** the security check and review still run and post their verdict (and the bot never approves it), and a maintainer reviews and merges it.
1. The security check passed and the review approved with `merge_ok` on the PR's **current** changes. Any automatic finding from `verify_patch.py` (a new package, model repo, container image, GitHub repo or domain, a risky command, a test-tag change) sets `merge_ok` to no.
2. It changes nothing under `.github/`, `.claude/`, `AGENTS.md`, `CLAUDE.md`, `REVIEW.md`, `SECURITY.md`, `LICENSE`, `auto-translations/`, `website/`. Those always wait for a maintainer.
3. No one with write access has "changes requested" as their latest review.
4. No commit message, title or description carries AI attribution (a `Co-Authored-By:` trailer for an AI, or a "Generated with …" footer). This is re-read on every pass. A PR with 250 or more commits waits for a maintainer: GitHub lists only the newest 250, so older commit messages, if any, cannot be checked.
5. An agent PR passed the patch checks (`agent-automerge-eligible`), and that label came from the automation or a writer. The fix agent adds it only when the issue came from a writer, or a writer added `agent-fix` after the last text from anyone else (issue body or comment). Otherwise the PR gets `needs-human`.
6. A fork PR (from a writer) changes nothing hardware CI would run after the merge (tested playbooks, shared dependency steps, test tags, platform lists), because OrchestrAI does not run fork code.
7. The required checks passed on the head commit, and the hardware gate (`Test Gate (Required)`) passed. `agent-no-hw-tests` skips the hardware wait only when the automation or a writer added it.
8. The branch is up to date with main (the gate updates same-repo branches itself) and has no conflicts.
9. The final approver answered `merge`.
10. `AGENT_AUTOMERGE` is not `off`, and the PR has neither `agent-hold` nor `needs-human`. If someone without write access removed either label, the PR holds until a writer adds and removes it again.

## Repository settings this needs

- **Settings → Actions → General → Workflow permissions: "Allow GitHub Actions to create and approve pull requests"** must be on. Without it the fix agent cannot open PRs and the checks cannot approve or block human PRs. The checks comment and the `agent/gate` status still work without it.
- Branch protection on `main`: keep "Require branches to be up to date" on, so the merge gate sees when main moved. Turn on "Dismiss stale pull request approvals when new commits are pushed"; the checks also dismiss their own earlier review when a PR changes.
- Once the canary passes, make `agent/gate` a required status check.

## Controls

| Control | Effect |
|---|---|
| Variable `AGENT_AUTOMERGE=off` | Everything runs and comments; nothing merges. |
| Variable `AGENT_FIX=off` | No fix attempts. |
| Variable `AGENT_PR_CHECKS=off` | No security checks or reviews. |
| Label `agent-hold` on a PR | Never merge it automatically. |
| Label `needs-human` | The fix agent skips the issue and the automation does not merge the PR; PR checks still run on new changes. Remove it to hand back. When a PR got it because its agent check errored three times on the same changes (for example a "not configured" setting), fix the cause, remove it, then re-run the check: `gh workflow run agent-pr.yml -R amd/playbooks --ref main -f pr=<N> -f force=true`. |
| Label `agent-skip` on an issue | The fix agent never picks it. |
| Label `agent-fix` on an issue | Attempt a fix now, even if it was declined before. |
| Label `agent-review-skip` on a PR | No agent checks. |
| Closing an agent PR unmerged | The fix agent does not retry that issue until `agent-fix` is applied. |

## Variables

| Variable | Default | Used for |
|---|---|---|
| `AGENT_RUNNER` | **required** | Runner label for jobs that call the gateway (internal network only). No fallback: if it is unset, those jobs fail rather than run with the key on another pool. |
| `AGENT_MODEL` | **required** | Fix agent (Claude Code) |
| `AGENT_MODEL_FALLBACK` | none | One retry if the fix agent's model fails |
| `AGENT_REVIEW_MODEL` | **required** | Reviewer |
| `AGENT_SECURITY_MODEL` | **required** | Security checker |
| `AGENT_APPROVER_MODEL` | **required** | Final approver (never the fix agent's model) |
| `AGENT_ISSUE_CHECK_MODEL` | **required** | Second opinion on declines and questions |
| `LLM_MODEL`, `LLM_JUDGE_MODEL` | **required** | Translation and its judge (`translate-playbooks.yml`) |
| `AGENT_LLM_BASE_URL` | **required** | The gateway's Anthropic endpoint, for Claude Code |
| `AGENT_CHAT_BASE_URL` | `LLM_BASE_URL`, only while `LLM_PROVIDER` is `openai` | The gateway's OpenAI-compatible endpoint (an `https://` URL), for the checker models. When it falls back, the checkers send the agent key to `LLM_BASE_URL` too, so set it if the translator moves to another endpoint. |
| `AGENT_LLM_USER` | none | `user` header, if the gateway asks for one |
| `AGENT_MERGE_METHOD` | `squash` | Merge method |
| `CLAUDE_CODE_VERSION` | **required** (an exact version) | Pins the Claude Code CLI. Every install route must report this version; the canary fails until it is set. Bump it with the model, and run the canary after. |

Secret: `AGENT_LLM_KEY`, either the gateway subscription key on its own or a JSON object of headers.

**Models live only in the repository variables marked required.** [`roles.json`](roles.json) maps each role to its variable. An empty `AGENT_MODEL` stops the fix agent, and any empty one fails the canary, with an error naming it; a checker posts "not configured" with the name instead. Use the gateway's dashed IDs. For the fix agent, `claude-opus-5-5[1m]` gives Claude Code the 1M-token context: Claude Code strips `[1m]` before calling the gateway, so the suffix is right here even though a raw API call rejects it. A workflow cannot change repository variables, so the model watch recommends changes in its tracking issue and a maintainer applies them.

## Safety design

- **The job that holds the key has no GitHub token scopes and no shell.** The fix agent can only read and edit playbook content in a checkout of main: permission deny rules block edits to `.github/`, `.claude/`, `.git/` and the agent instructions, and reads outside the checkout. Every script that runs after the agent starts runs from a copy taken before it started, so an edit cannot change what runs with the key. Nothing that contains a key value leaves the job. A separate job with a write token and no key verifies and publishes.
- **Nothing a stranger can trigger runs with the key.** PR events start only `agent-pr-trigger.yml`, which holds nothing; the checks themselves run from main and read PRs through the API. `issues: labeled` needs triage access.
- **PR code never runs in these workflows.** Diffs are data.
- **Every model is checked.** The fix agent's run fails if the gateway answered with a different model than requested.
- **Model text is neutralized before posting.** @-mentions and hidden markers are escaped and length is capped. The gates read a marker only from the last line of this automation's own comments, so PR or model text cannot forge one.
- **Security reports stay private.** When an issue reads like a security report, or the fix agent flags one, the automation only points to `SECURITY.md` and adds `needs-human`. The fix job also drops the patch and the agent's notes before uploading its result, since workflow artifacts in a public repository can be downloaded. A writer's `agent-fix` does not bring the patch back; a maintainer makes that change by hand.
- **What a model could not see cannot merge.** A diff too large to check in full fails the security check and is held from merging, without asking a model.
- **Three independent models must agree before anything merges**, none of which wrote the change, on top of every required and hardware check.
