# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Check a `claude -p --output-format json` result.

Fails when the run errored, produced no result, or ran on a model other than
the one requested: the gateway could alias or fall back silently, and a run on
the wrong model should not publish anything.

    check_run.py <result.json> <requested-model>
"""
from __future__ import annotations

import json
import re
import sys


def base_model(name: str) -> str:
    """claude-opus-5-5[1m] -> claude-opus-5-5, case-insensitive."""
    return re.sub(r"\[.*?\]$", "", name.strip()).lower()


def check(result: dict, requested: str) -> list[str]:
    problems = []
    if result.get("is_error"):
        problems.append(f"run ended in error: {result.get('subtype') or result.get('result', '')[:200]}")
    usage = result.get("modelUsage") or {}
    if not usage:
        problems.append("no modelUsage: the model never answered (credential, quota or network)")
    else:
        want = base_model(requested)
        used = [base_model(m) for m in usage]
        # Claude Code may also call a small model for housekeeping; the requested
        # model must be among those used.
        if not any(re.fullmatch(re.escape(want) + r"(-\d{4}-?\d{2}-?\d{2})?", u) for u in used):
            problems.append(f"requested {requested} but the gateway answered with {sorted(usage)}")
    return problems


def main() -> int:
    path, requested = sys.argv[1], sys.argv[2]
    try:
        with open(path, encoding="utf-8") as fh:
            result = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"::error::no readable Claude result ({exc})")
        return 1
    problems = check(result, requested)
    turns = result.get("num_turns")
    print(f"turns: {turns}  models: {sorted((result.get('modelUsage') or {}).keys())}")
    for p in problems:
        print(f"::error::{p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
