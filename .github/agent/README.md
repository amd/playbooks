# Agent automation: operator guide

Agents work every open issue and pull request in this repository. All model calls go through the AMD LLM gateway; no third-party AI service has access to the repository.

## What runs

| Workflow | When | What it does |
|---|---|---|
| `agent-fix.yml` | Nightly 07:00 UTC; on the `agent-fix` label; by hand | For **every** open issue it can act on, the fix agent (Claude Code, `AGENT_MODEL`) edits playbook content, asks for information or declines. A second model checks any decline or question. Deterministic patch checks (`verify_patch.py`) gate every fix, and a PR opens for each one that passes. Each issue gets one sticky comment saying what happened. |
| `agent-pr.yml` | When a PR opens or changes (through `agent-pr-trigger.yml`); hourly sweep; by hand | For **every** open PR, from people or the fix agent: a security check (`AGENT_SECURITY_MODEL`) and a review (`AGENT_REVIEW_MODEL`). Posts a sticky comment and the `agent/gate` commit status. On PRs from people it also leaves a GitHub review: approve, or request changes. |
| `agent-merge.yml` | Hourly; when CI finishes; after every check run | Deterministic gates on every open PR, then a final approver (`AGENT_APPROVER_MODEL`), then a merge. Each PR gets a sticky "Merge status" comment saying what it waits for. |
| `agent-canary.yml` | Weekly; by hand | Proves the runner installs Claude Code and that every model answers as the model requested. Opens `[agent] canary failing` when it doesn't. |
| `agent-models.yml` | Weekly (Saturdays 12:00 UTC); by hand | Lists the models on the gateway. When one is new, a current one is gone, or on the first run of the month, it evaluates the shortlisted models on this repository's own tasks (`.github/agent/model-evals/`, planted playbook bugs, real zh-CN sections) for every role, and opens one PR changing `.github/agent/models.json` when a model wins by 10 points and at least two test items. A maintainer merges it. The report is kept in the `[agent] model watch` issue. |

## When a PR merges automatically

All of these must hold:

1. The security check passed and the review approved with `merge_ok` on the PR's **current** changes.
2. It changes nothing under `.github/`, `.claude/`, `AGENTS.md`, `CLAUDE.md`, `REVIEW.md`, `auto-translations/`, `website/`. Those always wait for a maintainer.
3. An agent PR passed the patch checks (`agent-automerge-eligible`).
4. A fork PR changes no playbook with hardware tests, because OrchestrAI does not run fork code.
5. The required checks passed on the head commit, and the hardware gate (`Test Gate (Required)`) passed.
6. The branch is up to date with main (the gate updates same-repo branches itself) and has no conflicts.
7. The final approver answered `merge`.
8. `AGENT_AUTOMERGE` is not `off`, and the PR has neither `agent-hold` nor `needs-human`.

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
| Label `needs-human` | The agents stop and wait for a maintainer. Remove it to hand back. |
| Label `agent-skip` on an issue | The fix agent never picks it. |
| Label `agent-fix` on an issue | Attempt a fix now, even if it was declined before. |
| Label `agent-review-skip` on a PR | No agent checks. |
| Closing an agent PR unmerged | The fix agent does not retry that issue until `agent-fix` is applied. |

## Variables

| Variable | Default | Used for |
|---|---|---|
| `AGENT_RUNNER` | `ORCHESTRAI_WAIT_RUNNER` | Runner label for jobs that call the gateway (internal network only) |
| `AGENT_MODEL` | `models.json` → `fix` | Fix agent (Claude Code) |
| `AGENT_MODEL_FALLBACK` | none | One retry if the fix agent's model fails |
| `AGENT_REVIEW_MODEL` | `models.json` → `review` | Reviewer |
| `AGENT_SECURITY_MODEL` | `models.json` → `security` | Security checker |
| `AGENT_APPROVER_MODEL` | `models.json` → `approver` | Final approver (never the fix agent's model) |
| `AGENT_ISSUE_CHECK_MODEL` | `models.json` → `issue` | Second opinion on declines and questions |
| `LLM_MODEL`, `LLM_JUDGE_MODEL` | `models.json` → `translate`, `translate_judge` | Translation and its judge (`translate-playbooks.yml`) |
| `AGENT_LLM_BASE_URL` | `https://llm-api.amd.com/Anthropic` | Claude Code endpoint |
| `AGENT_CHAT_BASE_URL` | `https://llm-api.amd.com/Unified/v1` | Endpoint for the checker models |
| `AGENT_LLM_USER` | none | `user` header, if the gateway asks for one |
| `AGENT_MERGE_METHOD` | `squash` | Merge method |
| `CLAUDE_CODE_VERSION` | latest | Pins the Claude Code CLI |

Secret: `AGENT_LLM_KEY`, either the gateway subscription key on its own or a JSON object of headers.

**Models live in [`models.json`](models.json).** The model watch proposes changes to that file by PR, since a workflow cannot change repository variables. A repository variable with a role's name still overrides the file, so leave the model variables unset unless you want to pin one.

## Safety design

- **The job that holds the key has no GitHub token scopes and no shell.** The fix agent can only read and edit playbook content in a checkout of main: permission deny rules block edits to `.github/`, `.claude/`, `.git/` and the agent instructions, and reads outside the checkout. Every script that runs after the agent starts runs from a copy taken before it started, so an edit cannot change what runs with the key. Nothing that contains a key value leaves the job. A separate job with a write token and no key verifies and publishes.
- **Nothing a stranger can trigger runs with the key.** PR events start only `agent-pr-trigger.yml`, which holds nothing; the checks themselves run from main and read PRs through the API. `issues: labeled` needs triage access.
- **PR code never runs in these workflows.** Diffs are data.
- **Every model is checked.** The fix agent's run fails if the gateway answered with a different model than requested.
- **Model text is neutralized before posting.** @-mentions and hidden markers are escaped and length is capped. The gates read a marker only from the last line of this automation's own comments, so PR or model text cannot forge one.
- **What a model could not see cannot merge.** A diff too large to check in full fails the security check and is held from merging, without asking a model.
- **Three independent models must agree before anything merges**, none of which wrote the change, on top of every required and hardware check.
