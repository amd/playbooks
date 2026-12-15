# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Turn the AGENT_LLM_KEY secret into request headers for the AMD LLM gateway.

The secret may hold either the bare subscription key or a JSON object of headers
(the shape of LLM_EXTRA_HEADERS, e.g. {"Ocp-Apim-Subscription-Key": "..."}).
GitHub masks the secret as a whole, not a value pulled out of JSON, so every
header value is registered with ::add-mask:: before anything else prints.

    gateway.py mask            print ::add-mask:: for every header value
    gateway.py claude-headers  print ANTHROPIC_CUSTOM_HEADERS (Name: value lines)
    gateway.py scan FILE...    exit 1 if any secret header value appears in a file

Library use: headers() -> dict, for llm.py.
"""
from __future__ import annotations

import json
import os
import sys

KEY_HEADER = "Ocp-Apim-Subscription-Key"


def headers() -> dict[str, str]:
    raw = (os.environ.get("AGENT_LLM_KEY") or "").strip()
    if not raw:
        raise SystemExit("AGENT_LLM_KEY is not set")
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise SystemExit("AGENT_LLM_KEY looks like JSON but does not parse") from None
        out = {str(k): str(v) for k, v in parsed.items() if v}
    else:
        out = {KEY_HEADER: raw}
    user = (os.environ.get("AGENT_LLM_USER") or "").strip()
    if user and not any(k.lower() == "user" for k in out):
        out["user"] = user
    if not any(k.lower() == KEY_HEADER.lower() for k in out):
        raise SystemExit(f"AGENT_LLM_KEY has no {KEY_HEADER}")
    return out


def secret_values(hdrs: dict[str, str]) -> list[str]:
    raw = (os.environ.get("AGENT_LLM_KEY") or "").strip()
    vals = [v for k, v in hdrs.items() if k.lower() != "user" and len(v) >= 8] + [raw]
    return [v for v in vals if len(v) >= 8]


def _strings(obj) -> list[str]:
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return [obj] if isinstance(obj, str) else []


def runner_secrets() -> list[str]:
    """Values from the self-hosted runner's own credential files (registration key, OAuth
    client), so an agent that somehow read them cannot pass them on."""
    roots = {os.environ.get("AGENT_RUNNER_ROOT", ""), os.path.expanduser("~/actions-runner")}
    temp = os.environ.get("RUNNER_TEMP")
    if temp:
        roots.add(os.path.dirname(os.path.dirname(os.path.abspath(temp))))
    out = []
    for root in filter(None, roots):
        for name in (".credentials", ".credentials_rsaparams", ".runner"):
            try:
                with open(os.path.join(root, name), encoding="utf-8-sig") as fh:
                    out += [s for s in _strings(json.load(fh)) if len(s) >= 16 and "://" not in s]
            except (OSError, ValueError):
                continue
    return out


def redact(text: str, limit: int = 300) -> str:
    """Error text safe to log or post: every gateway secret replaced, then cut to LIMIT."""
    text = str(text)
    try:
        vals = secret_values(headers())
    except SystemExit:
        vals = []
    raw = (os.environ.get("AGENT_LLM_KEY") or "").strip()
    for v in sorted(set(vals + ([raw] if len(raw) >= 8 else [])), key=len, reverse=True):
        text = text.replace(v, "[redacted]")
    return text[:limit]


def scan(paths: list[str], hdrs: dict[str, str]) -> list[str]:
    """Files that contain a secret value: the gateway key or the runner's credentials."""
    secrets = secret_values(hdrs) + runner_secrets()
    hits = []
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if any(v in text for v in secrets):
            hits.append(p)
    return hits


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    hdrs = headers()
    if cmd == "mask":
        for k, v in hdrs.items():
            if k.lower() != "user":
                print(f"::add-mask::{v}")
        return 0
    if cmd == "claude-headers":
        print("\n".join(f"{k}: {v}" for k, v in hdrs.items()))
        return 0
    if cmd == "scan":
        hits = scan(sys.argv[2:], hdrs)
        for h in hits:
            print(f"secret value found in {h}", file=sys.stderr)
        return 1 if hits else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
