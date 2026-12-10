# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""The model for each automated role: a repository variable if set, otherwise
.github/agent/models.json. agent-models.yml changes that file by pull request.

    models.py <role>     print the model for a role (fix, security, review, ...)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def path() -> Path:
    # The fix job runs scripts from a copy outside the checkout; models.json is copied with them.
    copy = Path(os.environ.get("AGENT_PROMPT_DIR") or "/nonexistent") / "models.json"
    return copy if copy.exists() else ROOT / ".github" / "agent" / "models.json"


def load(p: Path | None = None) -> dict:
    return json.loads((p or path()).read_text(encoding="utf-8"))


def resolve(role: str) -> str:
    spec = load()["roles"][role]
    return (os.environ.get(spec["var"]) or "").strip() or spec["model"]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    print(resolve(sys.argv[1]))
