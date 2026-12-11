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
export ANTHROPIC_BASE_URL="${AGENT_LLM_BASE_URL:-https://llm-api.amd.com/Anthropic}"
# A placeholder: the gateway authenticates on the subscription-key header.
export ANTHROPIC_API_KEY="gateway-placeholder"
export CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
export CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1
export DISABLE_TELEMETRY=1
export DISABLE_AUTOUPDATER=1
unset CLAUDE_CODE_OAUTH_TOKEN GH_TOKEN GITHUB_TOKEN

# No Edit/Write allow rule: acceptEdits approves edits inside the working directory
# only, and headless mode refuses anything else. Deny rules win over everything. Edits stay in playbook
# content; reads stay out of the process environment and the rest of the machine.
DENY="Bash,WebFetch,WebSearch,Task,NotebookEdit"
for p in .github .claude .git .agent-in website auto-translations; do
  DENY="$DENY,Edit($p/**),MultiEdit($p/**),Write($p/**)"
done
for f in AGENTS.md CLAUDE.md REVIEW.md LICENSE SECURITY.md; do
  DENY="$DENY,Edit($f),MultiEdit($f),Write($f)"
done
# Not //home or ~ as a whole: a self-hosted runner's work directory (and so this
# checkout) usually lives under the runner user's home. Dotfiles there are denied.
for p in //proc //sys //dev //etc //root //run //var "~/.*"; do
  DENY="$DENY,Read($p/**),Grep($p/**),Glob($p/**)"
done
DENY="$DENY,Read(~/.*),Read(//proc/*/environ),Read(//proc/self/**)"
# Absolute directories the agent must never write: the copied scripts that run
# after it with the key, and any checkout it is not working in. Space-separated.
for p in ${AGENT_DENY_ABS:-}; do
  DENY="$DENY,Edit(/$p/**),MultiEdit(/$p/**),Write(/$p/**)"
done

run() {
  local model="$1"
  echo "model: $model" >&2
  "$CLAUDE_BIN" -p "$(cat "$PROMPT_FILE")" \
    --model "$model" \
    --output-format json \
    --max-turns "$TURNS" \
    --permission-mode acceptEdits \
    --allowedTools "Read,Grep,Glob" \
    --disallowedTools "$DENY" \
    > "$RESULT" 2> "${RESULT%.json}.stderr"
  local rc=$?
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
