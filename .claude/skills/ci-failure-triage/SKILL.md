---
name: ci-failure-triage
description: "Diagnose a failed playbook test run in amd/playbooks and decide whether to rerun, fix the playbook, or hand it to a maintainer. Use when someone says 'CI failed', 'Test Gate (Required) is red', 'why did the nightly fail', 'triage this [CI] issue', 'is this failure flaky', 'can I rerun this', 'a batch shows NOT RUN / NO RESULTS', or links a ci-test-failure issue or an Actions run of test-playbooks-orchestrai.yml or test-playbooks.yml. Covers how hardware CI is wired (OrchestrAI batches, device fleets, required platforms, the hardware gate), finding the failing job and log with gh, classifying the failure (playbook bug, upstream version drift, infra or runner, device offline, timeout), and closing or deduplicating [CI] issues. Not for writing new @test blocks or adding a device to a playbook (see CONTRIBUTING.md, section 4), not for agent-automation failures (agent-*.yml: agent-ops), not for translation runs (translation), and not for website or validation-only failures."
---

# Triage a failed playbook CI run

Two workflows test playbooks. Know which one failed before reading any log.

| Workflow file | Display name | Required check | What it runs |
|---|---|---|---|
| `.github/workflows/test-playbooks.yml` | Playbook Test Tooling | `Test Gate (Required Tests)` | No hardware. Selector tests (`test_build_test_matrix.py`), runner tests (`test_run_playbook_tests.py`), `test_prereq_validate.py`, `.github/tests/test_agent_automation.py`, Windows PowerShell 5.1 setup tests, and the translation pipeline tests (`.github/tests/test_translate_playbook.py`, job `Translation Pipeline Tests`, model faked; required since #1435). |
| `.github/workflows/test-playbooks-orchestrai.yml` | Test Playbooks (OrchestrAI) | `Test Gate (Required)` (the hardware gate) | Each playbook on real AMD Ryzen™ AI APUs and AMD Radeon™ GPUs through OrchestrAI: on PRs, nightly (`cron: '0 1 * * *'`), and by `workflow_dispatch`. |

`Test Gate (Required)` is `HARDWARE_CHECK` in `.github/scripts/agent/common.py`; the merge agent will not merge a PR until it passes (`.github/agent/README.md`, rule 5), except fork PRs and PRs labelled `agent-no-hw-tests` (`merge_prefetch.py`; full merge bar in the pr-triage skill).

## How hardware CI is wired

1. **Detect & Trigger** (one job). Picks entries `(locale, playbook, OS, device)`:
   - `pull_request`: only playbooks whose tests changed since the merge base (`build_test_matrix.py --mode changed`), plus entries a change to `orchestrai-config.yml` or the OrchestrAI scripts makes run differently (`orchestrai_config_changes.py`). A prose-only edit tests nothing. A change to a shared dependency in `playbooks/dependencies/` selects every playbook that uses it; a change to the test runner selects every playbook.
   - PRs run one device per family and OS (`pr_devices` in `.github/orchestrai-config.yml`: `ryzen_apu: [halo, stx, krk, grgh, halo_box]`, `radeon: [rx9070xt, rx7900xt, r9700, w7900]`), preferring a device in `required_platforms`.
   - `schedule`: every playbook, English and zh-CN, on every device in `tested_platforms`.
   - `orchestrai_matrix.py` drops devices in `skip_devices`, playbook/device pairs in `skip_playbook_devices`, and any device missing from the `ORCHESTRAI_DEVICE_TAGS` repository variable (with `::warning::skipping device(s) with no device_to_tags mapping`).
   - `orchestrai_trigger.py` starts one OrchestrAI run per batch (one device + OS, all its playbooks in a row on one machine).
2. **Test batches** (one job per batch, named like `Halo · Windows (32 playbooks)`) run on the self-hosted `ORCHESTRAI_WAIT_RUNNER`. Steps: `orchestrai_trigger.py --await-build`, `orchestrai_wait_build.sh` (prints `[live …]` progress via `orchestrai_follow.py`), `orchestrai_batch_verdict.py` (per-playbook verdict), an automatic retry for playbooks that provably never ran, then `Batch result`.
3. **Results by Device** merges every batch into a PASS / FAIL / NOT RUN / NO RESULTS grid. On `main` (nightly, or a dispatch with `playbook_ref` = `main`) it runs `create_failure_issues.py`, which opens or comments on one `[CI] <playbook> failed` issue per playbook, labelled `ci-test-failure`.
4. **Test Gate (Required)** fails when Detect & Trigger did not succeed, or when any batch job failed.

What makes a batch job fail: a playbook in `required_platforms` for that device and OS did not pass (marked ✦ in tables). A batch with no required playbook is `continue-on-error`: it shows red but does not fail the gate. A playbook in `tested_platforms` but not `required_platforms` (for example `grgh` on `comfyui-image-gen`) never blocks a PR.

Limits in `run_settings` (`.github/orchestrai-config.yml`): `max_test_case_duration: 90` minutes per playbook, `max_duration: 480` per batch, `acquire_timeout: 360` minutes queued for machines before the batch is NOT_RUN. A single `@test` block defaults to `timeout` 300 seconds (`run_playbook_tests.py`).

Fork PRs get no secrets: Detect & Trigger logs `OrchestrAI secrets ... not set — skipping OrchestrAI run` and nothing runs on hardware. A maintainer has to test it.

## Step 1: find the failing run and job

```bash
# Recent hardware runs (event, result, branch)
gh run list -R amd/playbooks --workflow test-playbooks-orchestrai.yml --limit 15 \
  --json databaseId,event,conclusion,createdAt,headBranch \
  -q '.[] | "\(.databaseId) \(.event) \(.conclusion) \(.createdAt[:10]) \(.headBranch)"'

# Jobs of one run that did not succeed
gh run view <run-id> -R amd/playbooks --json jobs \
  -q '.jobs[] | select(.conclusion!="success" and .conclusion!="skipped") | "\(.databaseId) \(.conclusion) \(.name)"'

# Failed-step logs (large: save to a temp file, then grep)
gh run view <run-id> -R amd/playbooks --log-failed > "$TMP/ci.log"
grep -E '##\[error\]|::warning::|FAILED|NOT_RUN|INTERRUPTED|NO RESULTS|Not retrying|Retrying|timed out|queued \(waiting' "$TMP/ci.log"

# One job only
gh run view <run-id> -R amd/playbooks --job <job-id> --log-failed

# Per-playbook verdicts (outcome, counts, infrastructure_reason, cause)
gh run download <run-id> -R amd/playbooks -p 'batch-results-*' -D "$TMP/results"
```

From a `[CI]` issue: the table links the batch job, the OrchestrAI run and (when exported) ReportPortal for each failing system. Start from the job link.

What the GitHub log contains: batch lifecycle (`stage …`, `N/M playbooks done`), `Batch build finished: <RESULT>`, and lines like `<playbook> (windows): FAILED (via summary.json groups, counts=...)` and `##[error]did not pass: <playbooks>`. It does **not** contain each test's stdout/stderr. That output is in the OrchestrAI run and ReportPortal, which need internal network access. If you cannot reach them, say so; do not guess the failing command from the verdict line alone.

For a `Playbook Test Tooling` failure, the log is complete in GitHub: read the failing unittest and fix the script or the test.

## Step 2: classify

Read the verdict first, then the pattern across systems and nights.

| Verdict / signature | Class | Meaning |
|---|---|---|
| `FAILED` with counts (`failed: 1`) | Test failure | A `@test` block exited non-zero. Needs the test output to go further. |
| `NOT_RUN`, cause `no_build` or `never_ran` | Infra | Never executed. These are `RETRY_CAUSES` in `orchestrai_verdict.py`; the job retries them once automatically. |
| `INTERRUPTED`, cause `did_not_finish` | Infra or hang | Started and was cut off. A hang and a lost machine look the same; never retried automatically. |
| `NO RESULTS` in Results by Device | GitHub side | The batch job uploaded no `batch.json` (job cancelled, runner lost, upload failed). |
| `queued (waiting for machines), N min so far`, then NOT_RUN | Device offline / fleet busy | No machine matched the device tags within `acquire_timeout`. |
| `::error::Timed out waiting for OrchestrAI pipeline build` or `OrchestrAI pipeline unreachable` | Infra | The wait step gave up; check the OrchestrAI run before assuming the playbook failed. |
| `Detect/trigger did not succeed — the pipeline did not run` | Config / controller | Read the Detect & Trigger log: missing repository variable (`ORCHESTRAI_WAIT_RUNNER`, `ORCHESTRAI_ROCM_MULTI_ARCH_INDEX_URL`), `the Control Plane refused the run`, invalid `orchestrai-config.yml` keys. Maintainer only. |
| `Test timed out after N seconds` | Timeout | A `@test` hit its `timeout`. Find out why it got slower before touching the number. |
| `setup failed` | Playbook bug | The test `setup` (venv activation) failed: usually the env was never created on that device. |
| `HTTP 502` from `gh` itself | GitHub | Retry the `gh` command; nothing to triage. |

Then decide which class it is from the pattern:

- **Same playbook fails on every system, every night, at the same commit** → playbook bug or upstream drift. Example: `unsloth-llms-finetuning` on 12 systems (#1410); `deepseek-v4-flash-ds4` on halo Linux (#1416).
- **It started failing with no commit touching it** → upstream drift: a new release of a package, app, model or driver the playbook installs unpinned. Compare the last passing and first failing nightly at the same or adjacent commit. Check `validatedVersions` in `playbook.json` and the shared steps in `playbooks/dependencies/*.md`.
- **Several unrelated playbooks fail on one batch (one device + OS) in one run, and pass on the next night at the same commit** → bad machine or run. Example: four playbooks on RX 7900 XT Windows in dispatch run 48431271409, all passing in nightly 48447185388 (#1412, #1413, #1414, #1415).
- **Fails only on one device family or memory size** → device constraint, not flakiness. Check `skip_playbook_devices`, `device_extra_tags` and `extra_tag_devices` in `orchestrai-config.yml` and the README `@device` / `@var` blocks.
- **Fails only in zh-CN** → translation drift: the localized README under `localized-playbooks/zh-CN/` lost a `@device`, `@os` or `@setup` change from English. Example: #1357 and #1308, addressed by #1389.
- **Fails on a PR that does not touch that playbook** → check whether it fails on `main`. A full-runner or shared-dependency change pulls in every playbook, so a known `main` failure (an open `ci-test-failure` issue) shows up there. Example: `open-webui-chat` (#1411) failing on the Halo Windows batch of PR run 48566904551.

Check open issues for the same playbook first:

```bash
gh issue list -R amd/playbooks --label ci-test-failure --state open \
  --json number,title,createdAt -q '.[] | "\(.number) \(.createdAt[:10]) \(.title)"'
gh issue list -R amd/playbooks --label ci-test-failure --state all --search "<playbook-id> in:title"
```

Older titles were per system: `[CI] <playbook> failed on <device> (<os>)` (#1357, #1390) and, before OrchestrAI, `[CI] <playbook> / <test-id> failed on <device> (<os>)` (#537, #640). Search all three forms when looking for history.

## Step 3: rerun or fix

**Rerun scope: the smallest one that answers the question.**

- `Playbook Test Tooling` red on something unrelated to the PR (runner hiccup): `gh run rerun <run-id> -R amd/playbooks --failed`. Rerun failed jobs only.
- Hardware failure you believe is infra: retest only that playbook on that device and OS. Do **not** use `Re-run failed jobs` on `test-playbooks-orchestrai.yml` for this: the batch job re-reads the OrchestrAI run IDs that Detect & Trigger already recorded, so it re-resolves the same results and does not retest a `FAILED` playbook (only the automatic retry of never-run playbooks can start a new OrchestrAI run). Use one of:
  ```bash
  # On main (the command every [CI] issue prints)
  gh workflow run test-playbooks-orchestrai.yml -R amd/playbooks \
    -f playbook_id=<id> -f device=<device> -f platform=<linux|windows> [-f locale=zh-CN]
  ```
  or, on a PR, a maintainer (write access) comments `!orc <id> device=<device> platform=<os>`. `!orc` uses `main`'s controller scripts and config, and the PR head's playbooks.
- Re-running all jobs of a hardware run re-tests every batch in it. Only do that when the whole run was lost (Detect & Trigger failed on infra, or every batch is NOT_RUN).
- A playbook that is `NOT_RUN` after the automatic retry (`Not retrying …: <reason>` in the log) stays unretested until a new run; report the reason, do not count it as a pass.

**Fix when the class is playbook bug, upstream drift, or translation drift.**

- Fix the README commands, pin or update the version that drifted, or sync the zh-CN copy with English, following the playbook-authoring skill. Keep `validatedVersions` in `playbook.json` true.
- Reproduce locally when you have the device:
  ```bash
  python .github/scripts/run_playbook_tests.py --playbook <id> --platform <linux|windows> --device <device>
  python .github/scripts/run_playbook_tests.py --playbook <id> --platform linux --device halo --locale zh-CN
  ```
  `--device` must be in `VALID_DEVICES` (`halo`, `grgh`, `mdsh`, `stx`, `krk`, `grgp`, `mdsp`, `rx7900xt`, `rx9070xt`, `r9700`, `w7900`). The Strix Halo laptop is `halo`; box SKUs like `halo_box` run as `halo` in CI (`device_runs_as`).
- Changes to `.github/` (config, scripts, workflows) always wait for a maintainer (`MAINTAINER_ONLY` in `.github/scripts/agent/common.py`). Propose them; do not expect them to auto-merge.

**Closing `[CI]` issues** (what maintainers do in this repo; reply wording is in the issue-response skill):

- Recovered: close after the playbook passed on the same device, OS and locale in three runs in a row, linking the latest run (#1386, #1385: three nightlies; #1366: two nightlies with a dispatch between them). Maintainers add the `ci::recovered` label to these. A single pass after a correlated one-batch failure is enough when the next nightly at the same commit passed (#1412–#1415).
- Duplicate: close into the per-playbook issue that now tracks every system and locale (#1403 into #1410; #1390 and #1392 into #1416).
- Do not close an issue that still fails in the latest nightly.

## Never do this to make CI green

- Do not edit `<!-- @test -->`, `<!-- @device -->`, `<!-- @os -->`, `<!-- @require -->`, `<!-- @setup -->` tags, or `tested_platforms` / `required_platforms` in `playbook.json`, to dodge a failure. `AGENTS.md` and `REVIEW.md` treat unexplained wiring changes as a defect, and the fix agent prompt forbids them outright.
- Do not raise a `timeout`, `max_test_case_duration` or `max_duration`, or add `continue_on_error=true` to a test, without first finding why it got slower. #845 is the model case: the `pip install amd-gaia` timeout came from an upstream release pulling in torch, it was fixed upstream, and "no timeout change ... is needed".
- Do not add a device to `skip_devices` or `skip_playbook_devices` for a failure that is not a proven hardware limit. Every existing entry documents the limit it works around (RAM ceiling, Vulkan allocation) and when to remove it.
- Do not rerun repeatedly hoping for green. One targeted rerun answers "infra or not"; a second failure on a different machine is a real failure.

## Known failure modes

- **GPU memory held by an earlier playbook** on a shared machine: `torch.OutOfMemoryError` with PyTorch itself holding under 1 GB. The bitsandbytes `ROCm binary not found` line in stderr was harmless noise and misdirected triage (#537). Fixed by freeing the GPU before every job (#613). Read the whole error, not the last stderr lines.
- **RAM eligibility ceiling**: Lemonade refuses models above 80% of system RAM, so `Qwen3.6-35B-A3B-GGUF` misses by 0.1 GB on 32 GB `stx` and looks flaky. Handled by `skip_playbook_devices` (`hermes-lemonade-server`, `openclaw-lemonade-server`, `github-slack-development-digest`, `openhands-getting-started`).
- **Mixed-memory fleet**: `krk` hosts are 32 GB and 64 GB, so the result depends on which machine the broker hands out. Handled per playbook: `device_extra_tags` pins `github-slack-development-digest` and `openhands-getting-started` to the 64 GB hosts (`krk: ["ram_64gb"]`), while `hermes-lemonade-server` and `openclaw-lemonade-server` skip `krk` in `skip_playbook_devices`.
- **Silent hang to the 90-minute ceiling**: `hermes-lemonade-server` sat in the ordinary 64 GB Halo batch, failed no assertion, and timed out at `max_test_case_duration`; it needed the `ram_128gb` tag (comment in `orchestrai-config.yml`, `device_extra_tags`).
- **Upstream dependency bloat → timeout**: `pip-install-amd-gaia-linux` exceeded 300 s on Gorgon Halo because amd-gaia 0.23.x pulled torch; amd-gaia 0.25.0 dropped it (#845).
- **zh-CN drift on a new device**: zh-CN `llama-factory-finetuning` skipped the venv steps on `grgh` but still ran `setup=activate-venv`, so `llamafactory-env/bin/activate: No such file or directory` every night (#1357, #1308; addressed by #1389).
- **One bad batch, several playbooks**: correlated failures on a single device + OS in one run that pass next night at the same commit (#1412–#1415).
- **LM Studio transient load / short ping timeout**: hardened by retrying `lms load` once and making the coding-prompt ping smaller with a longer socket timeout, a change made only after the cause was known (#550, for #454 and #478); a later recurrence was runner maintenance (#625).
- **Persistent runner state** (older self-hosted runners): `hermes --version` failed on one Windows machine until Hermes was reinstalled inside WSL and WSL restarted (#640).

## Report back

State: run ID and event, failing batch job(s), each failing playbook with device / OS / locale and whether it is required (✦), the verdict and cause, your class with the evidence (pattern across systems and nights, last passing run), the existing `ci-test-failure` issue if any, and the action (targeted rerun command, fix PR, or maintainer handoff). Say explicitly when the test output was not reachable.
