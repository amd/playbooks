---
name: translation
description: "Operate and review the playbook translation pipeline: .github/scripts/translate_playbook.py, the Translate Playbooks workflow (translate-playbooks.yml), the generated auto-translations/<locale>/ tree, the hand-maintained localized-playbooks/zh-CN/ twins, glossary.json, the judge model and quality threshold, and staleness in translation_accuracy.json. Use when someone says 'translate this playbook', 'why is the zh-CN page still English / stale', 'the translation run failed', 'Automated translation failed issue', 'review the l10n PR', 'review this zh-CN translation', 'proofread zh-CN', 'add a glossary term', 'stop it translating X as Y', 'retranslate everything', 'we changed LLM_MODEL', 'run translate_playbook.py locally / --dry-run', 'low quality score', or '_quality_report'. NOT for editing English playbook content or test wiring, or mirroring an English edit into its zh-CN twin (playbook-authoring), not for hardware test failures of zh-CN playbooks (ci-failure-triage), and not for changing or validating model variables beyond what LLM_MODEL / LLM_JUDGE_MODEL mean for translation (agent-ops)."
---

# Playbook translation pipeline

English under `playbooks/` is the only canonical, executable source. Two other trees sit beside it:

| Tree | Who writes it | Edit by hand? | Precedence at render time |
|---|---|---|---|
| `localized-playbooks/zh-CN/` | People (China team, maintainers, the fix agent) | Yes. Twins of English files, plus region-only playbooks with new ids | 1st |
| `auto-translations/<locale>/` | `translate_playbook.py` via `translate-playbooks.yml` | **Never.** Overwritten on every run | 2nd |
| `playbooks/` | People | Yes | English fallback |

Resolution is per file: a zh-CN overlay may override only `README.md` and still inherit the English `playbook.json` (`localized_only` defaults to `false` when an English playbook with the same id exists, #1192).

`AGENTS.md` and `.github/agent/README.md` put `auto-translations/` off limits for agents. `REVIEW.md` flags any hand edit there, and flags an English change whose zh-CN twin was not updated in the same PR.

## Decide what the request actually needs

- **Wrong term or register in machine output** (for example zh-CN `agent` rendered as 代理, or 您 instead of 你): change `.github/scripts/glossary.json` and bump `prompt_version` (see "Glossary"). Do not patch `auto-translations/`.
- **A zh-CN page must say something different from English** (regional mirror, different model, legal wording): edit or create the file under `localized-playbooks/zh-CN/` with the same relative path. This is where the China team's proofread text went (#1180).
- **English changed and a zh-CN twin exists**: update the twin in the same PR (rules below).
- **A translation is stale or missing**: check the manifest and the last workflow runs (see "Staleness" and "Known failure modes") before retranslating anything.

## How a run works (`.github/workflows/translate-playbooks.yml`)

Triggers:
- `push` to `main` touching `playbooks/**`: translates into `zh-CN` only (`DEFAULT_LOCALES`), and only the playbooks whose files changed. Adds `--dependencies` when a `.md` file under `playbooks/dependencies/` or a playbook folder changed.
- `schedule` `17 3 * * *`: nightly zh-CN pass over every playbook plus dependencies. Current files are skipped, so a quiet night is cheap (#1409).
- `workflow_dispatch` with inputs `playbook_id` (empty = all, plus dependencies), `locales` (comma list, or `all` = `ALL_LOCALES`, 30 locales; default `zh-CN`), `dry_run`. This is the only way to get locales other than zh-CN (#1162).

Jobs:
1. `find-pr` (GitHub-hosted) looks up the open PR from branch `l10n/translations` (`L10N_BRANCH`).
2. `translate` runs on `runs-on: ${{ vars.ORCHESTRAI_WAIT_RUNNER }}`, the OrchestrAI self-hosted pool that can reach the LLM endpoint (#1406). It carries the open PR's translations over with `git merge --squash -X theirs`, runs one `translate_playbook.py` call with `--jobs` = playbooks x locales + locales, then commits `auto-translations` and force-pushes `l10n/translations` with a lease (#1258). `timeout-minutes: 120`. `concurrency` is `cancel-in-progress: true`, so a newer push cancels a running one.
3. `open-pr` (GitHub-hosted) opens or refreshes the single PR titled `l10n: update translations` (label `translation`), and on failure opens or comments on the issue titled `Automated translation failed on <date>`.

`auto-translations/README.md` and the header comment of the workflow still say results are direct-pushed (`[skip ci]`). The job steps are what runs: results arrive as a PR from `l10n/translations`.

Settings (repository variables, read in the `translate` job `env:` as `vars.LLM_*`; #1418 moved them from secrets): `LLM_PROVIDER` (`anthropic` or `openai`), `LLM_BASE_URL`, `LLM_MODEL`, `LLM_JUDGE_MODEL`. Only `LLM_EXTRA_HEADERS` (auth headers as a JSON object) is a secret. While `AGENT_CHAT_BASE_URL` is unset and `LLM_PROVIDER` is `openai`, the agent checkers send their requests, with the agent key, to `LLM_BASE_URL` too: set `AGENT_CHAT_BASE_URL` before changing either (`.github/agent/README.md`). `.github/agent/roles.json` maps the `translate` and `translate_judge` roles to `LLM_MODEL` and `LLM_JUDGE_MODEL`. The model choice lives only in those variables, and `agent-models.yml` (`.github/scripts/agent/model_watch.py`) evaluates candidates and requires the judge to differ from the translator. Check the current values with:

```bash
gh variable list -R amd/playbooks
```

Claude model ids on the gateway are dashed (for example `claude-opus-5-5`), never dotted.

## What the script does (`.github/scripts/translate_playbook.py`)

Per file (`README.md`, `platform.md`, rendered `playbooks/dependencies/*.md`, plus `title`/`description` from `playbook.json`):

1. Strips the SPDX license header and re-attaches it verbatim.
2. Masks protected spans with sentinels, in this order: whole `<!-- @github-only -->…<!-- @github-only:end -->` blocks, every HTML comment (all `@os`/`@device`/`@require`/`@setup`/`@test` tags), fenced code blocks, a fixed set of raw HTML tags, and non-BMP characters (emoji: the gateway returns HTTP 500 when a response contains one).
3. Sends prose to `LLM_MODEL` at temperature 0 with a system prompt carrying the glossary. Docs over `MAX_CHUNK_CHARS` (6000) are split at `##`-`######` headings. A chunk that loses placeholders is retried, then re-sent as prose-only segments with sentinel-only lines passed through.
4. Structural gate: every sentinel restored, protected-span count equal to the source. A failure skips the file (never written broken). After the main pass, failed tasks are retried `--retries` times (default 2). Any file still failing makes the script exit 1.
5. Judge: `LLM_JUDGE_MODEL` (falls back to `LLM_MODEL` if unset) scores 0-100 (MQM/GEMBA, strict JSON). Below `LLM_QUALITY_THRESHOLD` (default 85) it makes one quality retry at higher temperature and keeps the better score.
6. Writes the file with a localized disclaimer from `.github/scripts/disclaimers.json` (README/platform only, never dependencies, never `localized-playbooks/`). Translated `playbook.json` holds only `id`, `title`, `description`, `"auto_translated": true`.
7. Records the entry in `auto-translations/<locale>/translation_accuracy.json` and rewrites `auto-translations/_quality_report.json` and `_quality_report.md` (the report lists files below 85 regardless of the threshold).

Output layout drops the `playbooks/` level: `auto-translations/<locale>/<core|supplemental>/<id>/<file>` and `auto-translations/<locale>/dependencies/<file>.md`. Only dependency docs a reader can reach (`@require`d or linked from a playbook doc) are translated. Translations of docs that are no longer reachable are deleted (`[drop]`).

The script never reads or writes `localized-playbooks/`.

## Staleness (when a file is retranslated)

`translation_is_current()` treats a manifest entry as current only when all of these hold:
- `source_sha256` equals the SHA-256 of the English file now,
- `prompt_version` equals `prompt_version` in `glossary.json`,
- `model` equals the `LLM_MODEL` in effect,
- the output file exists.

Otherwise the file is retranslated (and rescored). If only `judge_model` differs from `LLM_JUDGE_MODEL`, the existing translation is rescored in place (`[rescore]`), not retranslated. `--force` retranslates regardless.

Consequence: **changing `LLM_MODEL` retranslates every file of every locale the next time it is processed**. Bumping `prompt_version` has the same effect. For zh-CN the next nightly run touches every playbook and dependency, so expect one large `l10n: update translations` PR. Compare before changing anything:

```bash
grep -h '"model"\|"judge_model"' auto-translations/zh-CN/translation_accuracy.json | sort | uniq -c
gh variable list -R amd/playbooks | grep LLM_
```

Other locales only refresh on `workflow_dispatch` with `locales`, so after a model or prompt change they stay on the old model until someone dispatches them.

## Run it locally

From the repo root (Git Bash on Windows works; the script forces UTF-8 output). Add `PYTHONIOENCODING=utf-8` for any other Python that prints Chinese.

Masking check only, no model call:

```bash
python .github/scripts/translate_playbook.py --playbook <id> --locales zh-CN --dry-run
```

`--dry-run` is not read-only. It skips the model and judge but still runs the full write path:
- it overwrites `auto-translations/zh-CN/<cat>/<id>/README.md`, `platform.md` and `playbook.json` with the **English** text (plus disclaimer) whenever the recorded `model` differs from the one in effect, which is always the case with `LLM_MODEL` unset (it becomes `dry-run-model`);
- it records `quality_score: 100` for those files in `translation_accuracy.json`;
- it rewrites `_quality_report.json` and `_quality_report.md`;
- with `--dependencies` it can delete dependency translations that are no longer reachable.

Always revert afterwards and confirm a clean tree:

```bash
git restore --source=HEAD --staged --worktree -- auto-translations/
git clean -n -- auto-translations/    # review, then rerun with -f to delete new files
git status --short auto-translations/
```

In a dry run the masked text is restored without a model call, so the gate almost always passes. A dry run that prints `[FAIL] … protected-span count changed after restore` or exits 1 means the masking itself cannot round-trip the source. Fix the English Markdown, not the script, unless a maintainer asked for a script change. A dry run does not test what the model does to placeholders; only a real run (or the `dry_run` dispatch below) does.

Real translation needs `LLM_BASE_URL` and `LLM_MODEL` (the script exits 2 with `ERROR: set LLM_BASE_URL and LLM_MODEL (or use --dry-run).` otherwise), plus `LLM_PROVIDER`, `LLM_JUDGE_MODEL` and `LLM_EXTRA_HEADERS` for the endpoint. Export the same values the repository variables hold. Never paste the `LLM_EXTRA_HEADERS` value into an issue, PR, commit or log. Results go to `auto-translations/` and must not be committed by hand: use them to inspect output, then revert as above.

Other options (all exist in `main()`): `--playbooks a,b`, `--all-playbooks`, `--dependencies`, `--force`, `--jobs N`, `--retries N`, `--remediate [--min-score N]` (rescore judge errors, retranslate sub-threshold files), `--apply-disclaimers` and `--sync-github-only` (backfills that need no model and default to every locale present). Env: `LLM_MAX_TOKENS` (default 8192), `LLM_QUALITY_THRESHOLD` (default 85). `LLM_PROVIDER` defaults to `openai` when unset. `--remediate` writes a retranslated `README.md`/`platform.md` without the disclaimer block; follow it with `--apply-disclaimers --locales <locale>`.

To exercise the real pipeline without touching the PR branch, dispatch the workflow with `dry_run`. This **does** call the model; it only skips the carry-over, push and PR. The changed files come back as the `translations-dry-run` artifact:

```bash
gh workflow run translate-playbooks.yml -R amd/playbooks -f playbook_id=<id> -f locales=zh-CN -f dry_run=true
gh run list -R amd/playbooks --workflow translate-playbooks.yml --limit 3
gh run download <run-id> -R amd/playbooks -n translations-dry-run
```

## Glossary (`.github/scripts/glossary.json`)

- `do_not_translate`: brand, product and technical identifiers kept verbatim (rule 4 of the prompt). Only true identifiers. Descriptive words around a brand get translated, per the file's `_comment`.
- `preferred_terms.<locale>`: English term to fixed rendering (rule 7). zh-CN: `agent`/`agents` to 智能体, `coding agent(s)` to 编程智能体, `prompt(s)` to 提示词 (#1190).
- `style_rules.<locale>`: whole-document conventions (rule 8). zh-CN: address the reader as 你, never 您 (#1190, #1191).
- `prompt_version`: **bump it on every edit**, or cached translations never pick the change up. Merging a glossary change triggers no run by itself (the workflow watches `playbooks/**` only). Existing files change when their playbook next changes, on the nightly zh-CN pass, or on a dispatch.

## Reviewing a translation

Applies to the bot PR (`l10n: update translations`) and to hand edits of `localized-playbooks/zh-CN/`.

1. Scope. A bot PR touches `auto-translations/` only. A human PR must not touch `auto-translations/` at all.
2. Commands, code, paths, `@` tags identical to English. Compare fenced blocks and HTML comments (read-only; `-B` avoids writing `__pycache__`):

   ```bash
   python -B - playbooks/<cat>/<id>/README.md localized-playbooks/zh-CN/<cat>/<id>/README.md <<'EOF'
   import difflib, sys
   sys.path.insert(0, ".github/scripts")
   import translate_playbook as tp
   def spans(path):
       text = tp.DISCLAIMER_BLOCK_RE.sub("", open(path, encoding="utf-8").read())
       return [m.group(0).strip() for m in tp.FENCE_RE.finditer(text)] + tp.HTML_COMMENT_RE.findall(text)
   en, tr = spans(sys.argv[1]), spans(sys.argv[2])
   print(f"protected spans: en={len(en)} translated={len(tr)}")
   for line in difflib.unified_diff(en, tr, "en", "translated", lineterm="", n=0):
       print(line)
   EOF
   ```

   For `auto-translations/` the counts must match and the diff must be empty (the gate guarantees it, so any difference means a hand edit). For a zh-CN twin, every difference must be a deliberate regional change (for example the ModelScope source in `localized-playbooks/zh-CN/core/n8n-automation-gpt-oss/README.md`). Anything else is drift.
3. Inline code, link targets, image paths, flags and environment variables unchanged. Link text and alt text are translated.
4. Terminology: `do_not_translate` terms verbatim, `preferred_terms` used, zh-CN uses 你 (no 您, no 您的).
5. `playbook.json`: a bot file has only `id`, `title`, `description`, `auto_translated`. A twin `playbook.json` may override metadata (for example `primaryModel`, #1266). Never change `id`, `published_date` or `isNew`.
6. Scores: read `auto-translations/_quality_report.md` and the PR's `quality_issues`. `0` with `judge error: …` is a scoring failure, not a bad translation: `--remediate` rescores it.
7. Writing rules hold in every language: no possessive form of "AMD", no performance numbers, no internal hostnames or URLs.

## Keeping a zh-CN twin in step

The edit procedure is in the playbook-authoring skill (section 7); this is the review-side view. When an English file under `playbooks/` changes and the same relative path exists under `localized-playbooks/zh-CN/`:
- Make the same change in the twin in the same PR. Commands, code, version pins and paths stay identical to English. Translate new prose into Simplified Chinese matching the surrounding text, using the glossary renderings and 你.
- Keep the twin's deliberate regional differences. Do not overwrite the twin with the auto translation.
- Leave `@test`/`@device`/`@os`/`@require` wiring as English has it unless that is the task. zh-CN twins are run on hardware: `!orc <id> locale=zh-CN` on a PR, or `test-playbooks-orchestrai.yml` with the `locale` input.
- List twins for a playbook: `ls localized-playbooks/zh-CN/*/<id>/` and `ls localized-playbooks/zh-CN/dependencies/`.

## Known failure modes

- **Run fails at once with `ERROR: set LLM_BASE_URL and LLM_MODEL`** (#1419, runs 48606711589 and 48622148169): the LLM settings moved from secrets to repository variables while the workflow on `main` still read `secrets.*`. #1418 switched it to `vars.LLM_*`. If it recurs, compare `gh variable list` with the `env:` block of the `translate` job.
- **Every run queued, then cancelled; new playbooks never translated** (#1406): `runs-on: translation` named a runner label nobody carried. A job whose label matches no runner queues silently. After any runner change, confirm the run starts (`gh run list --workflow translate-playbooks.yml`).
- **Detect step dies on a dependencies-only push** (#1260, earlier #1187): `grep -E '^playbooks/(core|supplemental)/[^/]+/'` matches nothing and, under `bash -e -o pipefail`, kills the step before `DEPS=true`. Still unfixed in the workflow. The push step also requires a non-empty playbook list. The nightly run (#1409) or a dispatch with empty `playbook_id` catches the dependency docs up.
- **Cancelled push runs leave playbooks untranslated** (#1409): `cancel-in-progress` drops the earlier run when two merges land close together. Wait for the nightly run, or dispatch.
- **Rate limits break the structural gate at large fan-out** (#1067): 11 playbooks plus dependencies x 30 locales hit HTTP 429/504, and one file (`[ar]` n8n README) still failed the gate after retries. Push runs are zh-CN only since #1162. Dispatch `all` sparingly and for one playbook where possible.
- **Unreviewed bot PRs pile up** (#1256 consolidated seven): fixed by the single `l10n/translations` branch (#1258). A conflict that `-X theirs` cannot resolve stops the carry-over with "resolve its conflicts by hand".
- **Glossary change with no effect**: `prompt_version` not bumped, or no run reprocessed the files. #1190 needed a full zh-CN backfill to clear 您 from `auto-translations/zh-CN/`.
- **Hand edits to `auto-translations/` lost**: the next retranslation overwrites them. The China team's proofread text belongs in `localized-playbooks/zh-CN/` (#1180).
- **Twin drifts from English and fails on hardware** (#1365): the zh-CN `pytorch-rocm-llms` kept a floating `transformers>=5.9.0` pin after English was pinned, and failed on Linux. Port English changes to the twin in the same PR (#1127 aligned a pin in the `pytorch-finetuning` twin, #1389 step selection in the `llama-factory-finetuning` twin).
- **Overlay without full metadata broke OrchestrAI** (#1192): README-only overlays were read as `localized_only`. Fixed. A same-id overlay now inherits English metadata.
- **Model output prepended a stray `#` before `@github-only`**: the website kept it and rendered an empty heading. `@github-only` blocks are now masked whole. `--sync-github-only` repairs older files.
- **Gateway HTTP 500 on emoji in the response**: emoji are masked (`NON_BMP_RE`). Do not remove that masking.
