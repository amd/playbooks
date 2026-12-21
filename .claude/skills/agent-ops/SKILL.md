---
name: agent-ops
description: "Operate the agent automation in .github/workflows/agent-*.yml: what each workflow does and when it runs, the repository variables and the one secret it needs, dry-running the fix agent on one issue, running the canary, pausing merges or everything, reading run logs and artifacts, diagnosing failures (gateway errors, model mismatch reported by check_run.py, the agent runner offline, verify_patch.py verdicts) and acting on the weekly model watch. Use when someone says 'dry-run the fix agent on #N', 'run the canary', 'the agent run on #N failed', 'why did the fix agent not run on #N', 'stop the agents', 'pause auto-merge', 'the canary is failing', 'the gateway answered with a different model', 'agent jobs stuck in queue', 'what does the model watch want', 'change the agent model'. NOT for editing playbook content (playbook-authoring), judging whether an issue should have been fixed or declined (issue-response), reviewing a PR or reading why one has not merged (pr-triage), translation output (translation) or OrchestrAI hardware test failures (ci-failure-triage)."
---

# Operating the agent automation (amd/playbooks)

The operator guide is `.github/agent/README.md`; the agent rules are `AGENTS.md`. This skill is the
runbook. Every `gh` command below targets `-R amd/playbooks`. Changing variables, labels or
dispatching workflows needs write (variables: admin) access to the repository.

## 1. The workflows

| Workflow file (name) | Schedule (UTC) | Other triggers | What it does |
|---|---|---|---|
| `agent-fix.yml` (Agent Fix) | daily 07:00 | `agent-fix` label on an issue; dispatch with `issue`, `dry_run` | `select` picks issues (`select_issues.py`), `fix` runs Claude Code per issue on the agent runner, `publish` runs `verify_patch.py` then `publish.py` (PR, question or decline + one sticky comment) |
| `agent-pr-trigger.yml` (Agent PR Trigger) | none | `pull_request` opened/synchronize/reopened/ready_for_review | Holds nothing; its completion starts `agent-pr.yml` via `workflow_run` |
| `agent-pr.yml` (Agent PR Checks) | :15 every hour except 01:00-05:00 | after Agent PR Trigger; dispatch with `pr`, `force` | `pr_prefetch.py` selects PRs whose current diff fingerprint was not checked, `pr_check.py` runs the security check and review, `pr_post.py` posts the sticky comment, the `agent/gate` status and (human PRs) a review, then dispatches `agent-merge.yml` |
| `agent-merge.yml` (Agent Merge) | :45 every hour | after Test Playbooks (OrchestrAI), Validate Playbooks, Check Website, Playbook Test Tooling; dispatch with `pr` | `merge_prefetch.py` deterministic gates + "Merge status" comment, `merge_approve.py` final approver, `merge_act.py` merges or holds |
| `agent-canary.yml` (Agent Canary) | Monday 06:30 | dispatch | Installs Claude Code, checks the fix model answers as requested, probes every checker model; opens or updates `[agent] canary failing` (label `needs-human`), closes it on success |
| `agent-models.yml` (Agent Model Watch) | Saturday 12:00 | dispatch with `force` | Weekly model watch, see section 7 |

Jobs that call the gateway (`fix`, `check`, `approve`, `probe`, `evaluate`) run on
`${{ vars.AGENT_RUNNER }}`, the internal pool (no fallback: if the variable is unset, those jobs fail). Everything else runs
on `ubuntu-latest` with a GitHub token and no gateway key. Only the `amd/playbooks` repository runs
these; `agent-fix.yml` and `agent-models.yml` dispatches must use `--ref main` or the first job is skipped.

## 2. Variables and the secret

Secret (name only): `AGENT_LLM_KEY` - the gateway subscription key on its own, or a JSON object of
headers that includes `Ocp-Apim-Subscription-Key`. Never echo it; `gateway.py mask` registers every
header value with `::add-mask::` before anything prints.

| Variable | Read by | Purpose |
|---|---|---|
| `AGENT_RUNNER` | all gateway jobs | Runner label; required, no fallback |
| `AGENT_MODEL` | fix, canary, models | Fix agent model (Claude Code) |
| `AGENT_MODEL_FALLBACK` | fix | One retry on this model if `AGENT_MODEL` fails |
| `AGENT_SECURITY_MODEL`, `AGENT_REVIEW_MODEL` | agent-pr, canary, models | Security checker, reviewer |
| `AGENT_APPROVER_MODEL` | agent-merge, canary, models | Final approver; must differ from the fix model |
| `AGENT_ISSUE_CHECK_MODEL` | fix, canary, models | Second opinion on declines and questions |
| `LLM_MODEL`, `LLM_JUDGE_MODEL` | translate-playbooks, canary, models | Translator and its judge |
| `AGENT_LLM_BASE_URL` | fix, canary, models | Anthropic-style endpoint for Claude Code |
| `AGENT_CHAT_BASE_URL` | all gateway jobs | OpenAI-compatible endpoint for the checker models; when unset, `LLM_BASE_URL` stands in only while `LLM_PROVIDER` is `openai` |
| `AGENT_LLM_USER` | all gateway jobs | Optional `user` header |
| `CLAUDE_CODE_VERSION` | fix, canary, models | Pins the Claude Code CLI to an exact version; required (the canary fails while it is empty, and an install reporting another version is not used) |
| `AGENT_AUTOMERGE`, `AGENT_MERGE_METHOD` | agent-merge | `off` stops merges; merge method (default `squash`) |
| `AGENT_FIX`, `AGENT_PR_CHECKS` | agent-fix, agent-pr | `off` skips the workflow entirely |

Model IDs are the gateway's own, Claude ones dashed (`claude-opus-5-5`, never dotted). Every model
variable is required (`.github/agent/roles.json` maps each role to its variable). An empty
`AGENT_MODEL` stops the fix agent and any empty one fails the canary, both with
`Repository variable <VAR> is not set`; a checker reports "not configured" in its comment
instead. Workflows, prompts and PR text
name the variable, never its value. `AGENT_MODEL` holds the plain dashed ID; only there, a
trailing `[1m]` would ask Claude Code for the 1M-token context; Claude Code strips it before calling the
gateway, and `check_run.py` compares without it. Never put `[1m]` on a checker or translation
variable: `llm.py` sends the string as is and the gateway rejects it. Confirm any change with the
canary (section 4) before the next scheduled run.

```bash
gh variable list -R amd/playbooks
gh variable set AGENT_MODEL -R amd/playbooks --body claude-opus-5-5
gh variable delete AGENT_MODEL_FALLBACK -R amd/playbooks
```

Repository setting the fix agent and PR checks depend on: Settings -> Actions -> General ->
"Allow GitHub Actions to create and approve pull requests". Without it PR creation and reviews fail;
comments and the `agent/gate` status still work.

## 3. Dry-run the fix agent on one issue

`dry_run=true` runs the agent and every check (including `verify_patch.py`), but `publish.py` only
logs what it would comment, label, push and open. It still spends gateway calls.

```bash
gh workflow run agent-fix.yml -R amd/playbooks --ref main -f issue=<N> -f dry_run=true
gh run list -R amd/playbooks --workflow agent-fix.yml --limit 3
gh run watch <run-id> -R amd/playbooks
```

- `issue` bypasses the skip labels (`agent-skip`, `needs-human`, `needs-hardware`,
  `status::declined`, `new_playbook`), the "already answered" rule and the "maintainer closed the
  earlier agent PR" rule, but not an open agent PR for that issue (branch `agent/issue-<N>`). A
  closed issue or a PR number selects nothing.
- Read the result in the `Verify and publish` job log: lines starting `[dry-run] comment on #N`,
  `[dry-run] issue check on #N` and `[dry-run] would push agent/issue-<N> @ <sha> and open PR`
  followed by the PR body (files, changed lines, and the `needs_human` items if any). A rejected
  patch shows up as a `[dry-run] comment` titled "fix stopped by safety checks" with the reasons.
- The non-dry equivalent for a maintainer: add the `agent-fix` label to the issue
  (`gh issue edit <N> -R amd/playbooks --add-label agent-fix`). It is removed once an outcome is posted.

## 4. Run the canary

```bash
gh workflow run agent-canary.yml -R amd/playbooks --ref main
gh run view <run-id> -R amd/playbooks --log | grep -E "install route|model:|reply:|models:|answered as|::error::|NotConfigured"
```

Pass means: `Install Claude Code` printed an `install route:`; `Claude Code answers on the requested
model` printed `reply: 'ok'` and a `models:` list containing the fix model; `Checker models answer`
printed `<role>: <model>` and `<model> answered as ...` for security, review, approver, issue,
translate and translate_judge. Run it after any change to a model variable, `AGENT_RUNNER`,
`CLAUDE_CODE_VERSION` or the secret, and before re-enabling anything you paused.

## 5. Pause and resume

| To stop | Do | Undo |
|---|---|---|
| All merges (everything else keeps commenting) | `gh variable set AGENT_AUTOMERGE -R amd/playbooks --body off` | `--body on` or `gh variable delete AGENT_AUTOMERGE` |
| Fix attempts | `gh variable set AGENT_FIX -R amd/playbooks --body off` | delete the variable |
| Security checks and reviews | `gh variable set AGENT_PR_CHECKS -R amd/playbooks --body off` | delete the variable |
| One PR merging | `gh pr edit <N> -R amd/playbooks --add-label agent-hold` | `--remove-label agent-hold` |
| Fix agent on one issue, or merging of one PR | add `needs-human` (PR checks still run) | remove it to hand back |
| Fix agent on one issue | add `agent-skip` | remove it |
| Checks on one PR | add `agent-review-skip` | remove it |
| Canary or model watch | `gh workflow disable agent-canary.yml -R amd/playbooks` (same for `agent-models.yml`); they have no variable switch | `gh workflow enable ...` |
| A run in progress | `gh run cancel <run-id> -R amd/playbooks` | - |

With `AGENT_AUTOMERGE=off` the gate still runs and the comment reads "ready, but automatic merging is
switched off (AGENT_AUTOMERGE=off)" or "approved, not merged". `merge_act.py` re-reads labels and
the head SHA before merging, so `agent-hold` added mid-run still stops the merge.

## 6. Logs and artifacts

```bash
gh run list -R amd/playbooks --workflow <file>.yml --limit 10
gh run view <run-id> -R amd/playbooks                 # jobs and annotations
gh run view <run-id> -R amd/playbooks --log-failed    # only failed steps
gh run download <run-id> -R amd/playbooks -n <artifact> -D ./<artifact>
```

| Workflow | Artifact | Contents |
|---|---|---|
| agent-fix | `agent-in` (3 days) | `<N>/issue.json`: issue, comments, `playbooks_named` |
| agent-fix | `agent-result-<N>` (7 days) | `<N>/issue.json`, `base_sha`, `patch.diff`, `outcome.json`, `issue-check.json` (empty `patch.diff` = the agent run failed) |
| agent-pr | `pr-in`, `pr-check-<N>` | PR bundle; `check-<N>.json` with both verdicts |
| agent-merge | `merge-in`, `merge-decision-<N>` | PR bundle for the approver; `decision-<N>.json` (`merge`, hold, or `error`) |
| agent-models | `model-watch` (30 days) | `report.md`, `results.json` and the run's other outputs |

`verify_patch.py` writes `verdict.json` inside the publish job only and its stdout is discarded;
read the verdict from the `[dry-run]` lines, the issue comment or the PR body.
Each run's Summary page carries tables: "Agent fix: issue selection" (picked and skipped with
reasons) and "Agent merge gate" (every open PR with state and reason). On the PR or issue itself,
the sticky comments are the quickest read: fix agent (`<!-- agent-fix`), independent check
(`<!-- agent-issue-check`), PR checks (`<!-- agent-check`), merge status (`<!-- agent-gate`).

## 7. Weekly model watch

`agent-models.yml` lists the models the gateway serves. It evaluates when a model is new since the
last run, a current one is gone, on the first scheduled run of each month (day 1-7), or when
dispatched with `force=true`. Every role is scored on this repository's own tasks
(`.github/agent/model-evals/`, planted playbook bugs for the fix agent, real zh-CN sections for
translation). A role changes only when a challenger wins by 10 points and at least two test items,
or the current model is gone; the approver must differ from the fix model, review from security,
and the judge from the translator.

Repository variables are the single source of model choice; a workflow cannot change them, so the
watch never opens a PR. Every run rewrites the body of the open `[agent] model watch` tracking issue
(`model_publish.py`). When a role should move, it adds the `needs-human` label. It also adds a
comment with a "To apply" block of `gh variable set <VAR> --body <model>` commands, unless the
newest such comment already holds every recommended change (a role, its current model and the
recommended one). So a run that repeats the newest recommendation, or drops part of it because a
maintainer applied it, adds no comment, while a change that comes back after another is posted
again. The label comes off when a later run recommends no change, which includes a week with
nothing new to evaluate. To act on it:

1. Read the report (scores per role, "Why", any model "no longer on the gateway").
2. Run the listed `gh variable set` commands. To decline, comment with the reason; do not close the
   issue: its body carries the list of models already seen, and a closed one starts that list over.
3. Run the canary (section 4). If it fails, set the variable back.
4. A change to `LLM_MODEL` re-translates every zh-CN machine translation
   (`auto-translations/zh-CN/`: every playbook and shared dependency doc, never the
   `localized-playbooks/zh-CN/` twins) on the next weekly translation run (Mondays 03:17 UTC); a
   change to `LLM_JUDGE_MODEL` re-scores them then. To start at once, run
   `gh workflow run translate-playbooks.yml -R amd/playbooks --ref main` (no `playbook_id`, so
   every playbook and dependency doc, in zh-CN). Other locales change only when a dispatch
   translates them (both variables are staleness keys, see #1418 and the translation skill).

To evaluate every role now, whatever has changed:

```bash
gh workflow run agent-models.yml -R amd/playbooks --ref main -f force=true
```

The evaluate job has a 300-minute timeout and its own time budget; the published report names only
evaluated models and their scores. Keep it that way: no gateway prices, capacity or usage figures.

## 8. Diagnosing failures

**Gateway errors** (checker models, `llm.py`): 408, 429 and 5xx are retried with backoff; the final
error is `<model>: HTTP <code>: ...`, `<model>: endpoint unreachable: ...` or `malformed response`.
Effects: PR checks post status `pending` and retry on the next hourly sweep; the final approver
decision becomes `error` ("did not answer; trying again on the next pass"); the issue check posts
"Independent check: did not run". `gateway.py` stops before any call with `AGENT_LLM_KEY is not
set`, `AGENT_LLM_KEY looks like JSON but does not parse`, or `AGENT_LLM_KEY has no
Ocp-Apim-Subscription-Key`: fix the secret, not the code.

**Checker endpoint not configured**: when `AGENT_CHAT_BASE_URL` is unset and `LLM_BASE_URL` cannot
stand in (it does only while `LLM_PROVIDER` is `openai`), or the value is not a plain `https://` URL
(an ASCII host name, not percent-encoded, and, if any, a port number up to 65535; no user name,
password, spaces or hidden characters), `llm.py` raises `NotConfigured` before any call. The
canary's checker probe fails with it, the PR check comment shows "not configured: …", the issue
check posts "The checker is not configured: …" and the merge note says "The final approver is not
configured: …". An unset or conflicting checker model variable, or a missing prompt file, is
reported the same way. A PR check that errors counts toward three tries on the same changes, as any
error does: after the third, the PR gets `needs-human` and later sweeps skip those changes (a push
that changes the PR's own files is checked again; an update from main is not). Fix the setting, then
on each PR whose check comment says "incomplete after N tries" (N is 3 or more), remove
`needs-human` and re-check:
`gh workflow run agent-pr.yml -R amd/playbooks --ref main -f pr=<PR> -f force=true`. Leave a
`needs-human` that someone added on purpose. An issue whose decline or question could not be checked
gets `needs-human` at once, in place of `agent-declined` or `status::needs-info`, since nothing runs
the check again by itself: decide it by hand, or once the setting is fixed, remove `needs-human`
(and an older `agent-declined` or `status::needs-info`, if one is still on it) to hand the issue
back to the nightly run, or run the fix agent on it now:
`gh workflow run agent-fix.yml -R amd/playbooks --ref main -f issue=<ISSUE>`, which, like a label
run, is not stopped by `needs-human`, `agent-declined` or `status::needs-info`. Neither counts as a
request for a fix. Adding `agent-fix` does (merge condition 5 in `.github/agent/README.md`): on an
issue with text from someone without write access, a PR from the run it starts could then merge
automatically, so read the issue first.

**Model mismatch** (`check_run.py`, fix agent and canary). Its `::error::` lines:
- `requested X but the gateway answered with [...]`: the gateway aliased or fell back. Set
  `AGENT_MODEL` to an ID the gateway serves under that name.
- `no modelUsage: the model never answered (credential, quota or network)`.
- `run ended in error: <subtype>`, for example the max-turns limit (60 for the fix agent).
`run_claude.sh` then retries once on `AGENT_MODEL_FALLBACK` from a clean tree, if set. A run that
still fails uploads an empty `patch.diff`, and the issue gets "attempt did not finish".

**Runner offline**: gateway jobs sit in `queued` while the `ubuntu-latest` jobs finish. Check
`gh run list -R amd/playbooks --workflow agent-fix.yml --status queued` and the value of
`AGENT_RUNNER`. Every agent workflow with a concurrency group uses `cancel-in-progress: false`, so
a stuck run holds its group. Agent Fix also sets `queue: max`, so up to 100 later runs wait behind
it; the other groups keep GitHub's default of one waiting run, which a newer run replaces. Runs
waiting on a group show as `pending` (`--status pending`). Cancel the stuck run, and the stale
waiting ones.

**Claude Code install**: `install_claude.sh` tries the native installer, then npm, then the Python
Agent SDK, and logs `install route: ...`. `could not install the Claude Code CLI by any route` means
the pod lost outbound access or the pinned `CLAUDE_CODE_VERSION` does not exist.

**`verify_patch.py` verdicts** (in the publish log and the issue comment):
- `reject` - never published; the issue gets `agent-declined` and the reasons. Causes: a path outside
  `playbooks/core/`, `playbooks/supplemental/`, `playbooks/dependencies/`,
  `localized-playbooks/zh-CN/` and `playbooks/dependency-versions.json`; binary files; a changed CI-owned
  `playbook.json` field (`id`, `tested_platforms`, `required_platforms`, `published`,
  `published_date`, `isNew`); the possessive brand form; an internal AMD host; the patch not applying
  to main; `validate_playbooks.py` or `gen_issue_template_playbooks.py --check` failing.
  `verification crashed` means the script itself failed; read the log above it.
- `needs_human` - PR opens with `needs-human` and never auto-merges. Causes: risky shell patterns,
  `sudo`, a new link domain, changed `@test`/`@device`/`@os`/`@require`/`@setup`/`@hidden` tags, a missing zh-CN twin update,
  something that looks like a performance number, a deleted file or a new non-Markdown file, an edited
  script, or more than 6 files / 160 changed lines.
- `eligible` - labelled `agent-automerge-eligible`; still needs checks, hardware tests and the approver.
- `base_sha is not on main; skipped` - the agent ran on a commit no longer on main. Re-run.
- `The agent output contained a credential; discarded.` - `gateway.py scan` found a key value in
  the output; nothing was published. Treat as an incident and rotate the secret.

**PR not merging** (the full merge bar is in the pr-triage skill): read its "Merge status" comment; the reason is from `merge_prefetch.py`
(waiting for the check of the current changes, maintainer-only path, `Test Gate (Required)` pending
or failed, behind main, held by the final approver, `AGENT_AUTOMERGE=off`). Changes under `.github/`,
`.claude/`, `AGENTS.md`, `CLAUDE.md`, `REVIEW.md`, `auto-translations/`, `website/`, `LICENSE` or `SECURITY.md`
always wait for a maintainer.

## Known failure modes from repository history

- **Runner label with no runners.** `translate-playbooks.yml` ran on `runs-on: translation` after
  no runner carried that label; every run queued until the next push cancelled it, and English
  edits stopped reaching zh-CN (#1406). The agent jobs run on the pool named by `AGENT_RUNNER`; when jobs only queue, check the label first.
- **Hung endpoint with no timeout.** One translate step held its concurrency slot for 18+ hours on an
  unresponsive LLM endpoint and nothing alerted (#1045). The agent jobs have `timeout-minutes` (fix 60,
  check 30, approve 20, evaluate 300); a timeout is a gateway problem, not a prompt problem.
- **Header secret with invalid JSON.** The translation header secret once held invalid JSON (#1045).
  The same shape in `AGENT_LLM_KEY` stops every agent job at `gateway.py`.
- **Secrets moved to variables, workflow still reading `secrets.`** (#1418). Translation settings
  moved to repository variables while `translate-playbooks.yml` still read `secrets.`, so it got
  empty values and the next run failed at once (#1419). When a setting moves, update every
  `vars.`/`secrets.` reference in `.github/workflows/agent-*.yml` and run the canary. Translation-side
  symptoms are in the translation skill.
- **Model IDs written outside the variables.** Only the repository variable decides what runs, so a
  model ID copied into a PR description, prompt or doc goes stale the next time the variable changes.
  Name the variable (`AGENT_MODEL`), not its value, and keep the value a plain dashed ID with no
  `[1m]`. `check_run.py` and the model watch compare without a `[1m]` suffix, so adding or dropping it
  triggers neither a mismatch nor a recommendation. Confirm the value against the gateway with the
  canary.

## Checklist after any operational change

- [ ] `gh variable list -R amd/playbooks` shows the intended values (dashed model IDs, no stray `off`).
- [ ] Agent Canary is green on the latest run, and `[agent] canary failing` is closed.
- [ ] A dry run of Agent Fix on one open issue shows the expected `[dry-run]` lines.
- [ ] The next Agent Merge run summary lists open PRs with sensible reasons.
