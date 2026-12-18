#!/usr/bin/env bash
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
#
# Install the Claude Code CLI on the agent runner and print the path to it.
# The runner is an ephemeral pod, so this runs on every job. Tries, in order:
#   1. the native installer (claude.ai/install.sh), at CLAUDE_CODE_VERSION (required, exact);
#   2. npm, if node is on the runner;
#   3. the Python Agent SDK, which bundles the CLI (PyPI is reachable from the pool).
# The agent-canary workflow records which route worked. Every route's result must report
# exactly CLAUDE_CODE_VERSION, or it is not used.
set -uo pipefail

VERSION="${CLAUDE_CODE_VERSION:-}"
# The agent runs with repository write access, so an unpinned or loosely pinned CLI is not used.
if ! [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "::error::CLAUDE_CODE_VERSION must be an exact version such as 2.1.345 (got '${VERSION}')" >&2
  exit 1
fi
BIN_DIR="${RUNNER_TEMP:-/tmp}/claude-bin"
mkdir -p "$BIN_DIR"

# True when the CLI at $1 runs and, if an exact version is pinned, reports that version.
version_ok() {
  local v
  v=$("$1" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
  [ -n "$v" ] || return 1
  if [ "$v" != "$VERSION" ]; then
    echo "::warning::$1 reports Claude Code $v, not the pinned $VERSION; not using it" >&2
    return 1
  fi
  echo "Claude Code $v" >&2
}

use() {
  if version_ok "$1"; then
    ln -sf "$1" "$BIN_DIR/claude"
    echo "$BIN_DIR/claude"
    exit 0
  fi
}

found() {
  if command -v claude >/dev/null 2>&1; then
    use "$(command -v claude)"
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
    && use "$BIN_DIR/npm/node_modules/.bin/claude"
fi

echo "install route: Python Agent SDK (bundled CLI)" >&2
python3 -m venv "$BIN_DIR/venv" >&2 && "$BIN_DIR/venv/bin/pip" install --quiet claude-agent-sdk >&2  # its bundled CLI must still report $VERSION (version_ok)
CLI=$(find "$BIN_DIR/venv" -path '*claude_agent_sdk*' -name claude -type f 2>/dev/null | head -1)
if [ -n "$CLI" ]; then
  chmod +x "$CLI"
  use "$CLI"
fi

echo "::error::could not install the Claude Code CLI by any route" >&2
exit 1
