# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""The model for each automated role. Model choice lives only in repository
variables; .github/agent/roles.json maps each role to its variable.
agent-models.yml recommends changes in a needs-human issue.

    models.py <role>     print the model for a role (fix, security, review, ...)
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class Unset(RuntimeError):
    """The repository variable for a role is empty."""


def path() -> Path:
    # The fix job runs scripts from a copy outside the checkout; roles.json is copied with them.
    copy = Path(os.environ.get("AGENT_PROMPT_DIR") or "/nonexistent") / "roles.json"
    return copy if copy.exists() else ROOT / ".github" / "agent" / "roles.json"


def load(p: Path | None = None) -> dict:
    return json.loads((p or path()).read_text(encoding="utf-8"))


def current(role: str) -> str:
    """The role's model, or "" when its variable is not set."""
    return (os.environ.get(load()["roles"][role]["var"]) or "").strip()


# Checkers of the fix agent's work, which must not be the model that did the work.
INDEPENDENT = ("security", "review", "approver", "issue")
FIX_VARS = ("AGENT_MODEL", "AGENT_MODEL_FALLBACK")


def same_base(a: str, b: str) -> bool:
    strip = lambda m: re.sub(r"\[.*?\]$", "", m.strip()).lower()  # noqa: E731
    return bool(a and b) and strip(a) == strip(b)


def resolve(role: str) -> str:
    model = current(role)
    var = load()["roles"][role]["var"]
    if not model:
        raise Unset(f"Repository variable {var} is not set: set it to the gateway model for the {role} role "
                    f"(gh variable set {var} --body MODEL_ID -R amd/playbooks).")
    if role in INDEPENDENT:
        for fv in FIX_VARS:
            if same_base(model, os.environ.get(fv) or ""):
                raise Unset(f"{var} names the same model as {fv}; a checker must be a different model from the "
                            "fix agent it checks.")
    if role == "review" and same_base(model, os.environ.get("AGENT_SECURITY_MODEL") or ""):
        raise Unset(f"{var} names the same model as AGENT_SECURITY_MODEL; the two PR checks must differ.")
    return model


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        print(resolve(sys.argv[1]))
    except Unset as e:
        print(f"::error::{e}", file=sys.stderr)
        sys.exit(1)
