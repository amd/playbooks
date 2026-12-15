#!/usr/bin/env bash
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
#
# Run Claude Code headless against the AMD LLM gateway, then check the result.
#   run_claude.sh <prompt-file> <result-json> <max-turns>
# Environment: CLAUDE_BIN, AGENT_MODEL, AGENT_MODEL_FALLBACK (optional),
# AGENT_LLM_KEY, AGENT_LLM_BASE_URL. The job that runs this has no GitHub token.
# Tools: read and edit files in the checkout only. No shell, no web, no subagents.
# Run this from a copy of the scripts outside the checkout: the agent can edit the
# checkout, so no code from it may run after the agent starts.
set -uo pipefail

PROMPT_FILE="$1"
RESULT="$2"
TURNS="${3:-40}"
HERE="$(cd "$(dirname "$0")" && pwd)"
AGENT_MODEL="$(python3 "$HERE/models.py" fix)" || exit 1

python3 "$HERE/gateway.py" mask
ANTHROPIC_CUSTOM_HEADERS="$(python3 "$HERE/gateway.py" claude-headers)" || exit 1
export ANTHROPIC_CUSTOM_HEADERS
unset AGENT_LLM_KEY
if [ -z "${AGENT_LLM_BASE_URL:-}" ]; then
  echo "::error::Set the repository variable AGENT_LLM_BASE_URL to the gateway's Anthropic endpoint" >&2
  exit 1
fi
export ANTHROPIC_BASE_URL="$AGENT_LLM_BASE_URL"
# A placeholder: the gateway authenticates on the subscription-key header.
export ANTHROPIC_API_KEY="gateway-placeholder"
export CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
export CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1
export DISABLE_TELEMETRY=1
export DISABLE_AUTOUPDATER=1
# No memory carried between runs or into the fallback run: auto memory off, and each run
# gets its own empty config directory (a reused runner's ~/.claude is never loaded).
export CLAUDE_CODE_DISABLE_AUTO_MEMORY=1
unset CLAUDE_CODE_OAUTH_TOKEN GH_TOKEN GITHUB_TOKEN

# No Edit/Write allow rule: acceptEdits approves edits inside the working directory
# only, and headless mode refuses anything else. Deny rules win over everything. Edits stay in playbook
# content; reads stay out of the process environment and the rest of the machine.
DENY="Bash,WebFetch,WebSearch,Task,NotebookEdit"
for p in .github .claude .git .agent-in website auto-translations; do
  DENY="$DENY,Edit($p/**),MultiEdit($p/**),Write($p/**)"
done
for f in AGENTS.md CLAUDE.md REVIEW.md LICENSE SECURITY.md .gitmodules .gitattributes; do
  DENY="$DENY,Edit($f),MultiEdit($f),Write($f)"
done
# Instruction files Claude Code loads from any directory it reads: never at any depth.
# Nor git metadata at any depth (a nested .git file or directory makes a submodule or gitlink).
for f in "**/CLAUDE.md" "**/CLAUDE.local.md" "**/AGENTS.md" "**/.claude/**" "**/.mcp.json" "**/.git" "**/.git/**"; do
  DENY="$DENY,Edit($f),MultiEdit($f),Write($f)"
done
# Reads are allowed only inside the checkout (the --allowedTools rules below), so
# the runner's own files (.credentials, .runner, _diag/) one level up are out of
# reach. Verified with Claude Code 2.1.345: a bare "Read" allow rule reads them.
# The denies here are a second layer. Not //home or ~ as a whole: a self-hosted
# runner's work directory usually lives under the runner user's home.
for p in //proc //sys //dev //etc //root //run //var "~/.*"; do
  DENY="$DENY,Read($p/**),Grep($p/**),Glob($p/**)"
done
DENY="$DENY,Read(~/.*),Read(//proc/*/environ),Read(//proc/self/**)"
# The runner's install and work directories, above the checkout.
# AGENT_RUNNER_ROOT names the runner's install directory when _work is not inside it.
if [ -n "${RUNNER_TEMP:-}" ]; then
  WORK_DIR="$(dirname "$RUNNER_TEMP")"
  RUNNER_ROOT="${AGENT_RUNNER_ROOT:-$(dirname "$WORK_DIR")}"
  for p in "$RUNNER_ROOT/.*" "$RUNNER_ROOT/_diag/**" "$WORK_DIR/_temp/**" "$WORK_DIR/_actions/**"; do
    DENY="$DENY,Read(/$p),Grep(/$p),Glob(/$p)"
  done
fi
# Absolute directories the agent must never write: the copied scripts that run
# after it with the key, and any checkout it is not working in. Space-separated.
for p in ${AGENT_DENY_ABS:-}; do
  DENY="$DENY,Edit(/$p/**),MultiEdit(/$p/**),Write(/$p/**)"
done

run() {
  local model="$1"
  echo "model: $model" >&2
  local cfg
  cfg="$(mktemp -d)" || return 1
  CLAUDE_CONFIG_DIR="$cfg" "$CLAUDE_BIN" -p "$(cat "$PROMPT_FILE")" \
    --model "$model" \
    --output-format json \
    --max-turns "$TURNS" \
    --permission-mode acceptEdits \
    --allowedTools "Read(./**),Grep(./**),Glob(./**)" \
    --disallowedTools "$DENY" \
    > "$RESULT" 2> "${RESULT%.json}.stderr"
  local rc=$?
  rm -rf "$cfg"
  python3 "$HERE/check_run.py" "$RESULT" "$model"
  local ok=$?
  [ $rc -eq 0 ] && [ $ok -eq 0 ]
}

if run "$AGENT_MODEL"; then
  exit 0
fi
if [ -n "${AGENT_MODEL_FALLBACK:-}" ]; then
  echo "::warning::$AGENT_MODEL did not complete; retrying once with $AGENT_MODEL_FALLBACK" >&2
  # Start the fallback from a clean tree so it does not build on a half-finished edit.
  rm -f .agent-out/outcome.json
  git checkout -- . 2>/dev/null; git clean -fdxq -e .agent-in -e .agent-out 2>/dev/null
  run "$AGENT_MODEL_FALLBACK" && exit 0
fi
tail -n 20 "${RESULT%.json}.stderr" >&2 || true
exit 1
