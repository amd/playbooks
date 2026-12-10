#!/usr/bin/env bash
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
#
# Install the Claude Code CLI on the agent runner and print the path to it.
# The runner is an ephemeral pod, so this runs on every job. Tries, in order:
#   1. the native installer (claude.ai/install.sh), at CLAUDE_CODE_VERSION if set;
#   2. npm, if node is on the runner;
#   3. the Python Agent SDK, which bundles the CLI (PyPI is reachable from the pool).
# The agent-canary workflow records which route worked.
set -uo pipefail

VERSION="${CLAUDE_CODE_VERSION:-}"
BIN_DIR="${RUNNER_TEMP:-/tmp}/claude-bin"
mkdir -p "$BIN_DIR"

found() {
  if command -v claude >/dev/null 2>&1; then
    ln -sf "$(command -v claude)" "$BIN_DIR/claude"
    echo "$BIN_DIR/claude"
    exit 0
  fi
}

export PATH="$HOME/.local/bin:$PATH"
found

if command -v curl >/dev/null 2>&1; then
  echo "install route: native installer" >&2
  if curl -fsSL --max-time 120 https://claude.ai/install.sh -o "$BIN_DIR/install.sh"; then
    bash "$BIN_DIR/install.sh" ${VERSION:+"$VERSION"} >&2 && found
  fi
fi

if command -v npm >/dev/null 2>&1; then
  echo "install route: npm" >&2
  npm install --silent --prefix "$BIN_DIR/npm" "@anthropic-ai/claude-code${VERSION:+@$VERSION}" >&2 \
    && ln -sf "$BIN_DIR/npm/node_modules/.bin/claude" "$BIN_DIR/claude" && echo "$BIN_DIR/claude" && exit 0
fi

echo "install route: Python Agent SDK (bundled CLI)" >&2
python3 -m venv "$BIN_DIR/venv" >&2 && "$BIN_DIR/venv/bin/pip" install --quiet claude-agent-sdk >&2
CLI=$(find "$BIN_DIR/venv" -path '*claude_agent_sdk*' -name claude -type f 2>/dev/null | head -1)
if [ -n "$CLI" ]; then
  chmod +x "$CLI"
  ln -sf "$CLI" "$BIN_DIR/claude"
  echo "$BIN_DIR/claude"
  exit 0
fi

echo "::error::could not install the Claude Code CLI by any route" >&2
exit 1
