# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Deterministic gate between the fix agent and a pull request. No LLM involved.

Applies the agent's patch to a clean checkout of main, then decides:
  reject       - never publish (paths outside playbook content, binary files,
                 CI-owned fields, "AMD's", or validators fail);
  needs_human  - publish the PR, but never auto-merge it (risky commands, new
                 domains, test-block changes, a missing zh-CN twin, a large diff);
  eligible     - may auto-merge once the reviewer model approves and every
                 check, including the hardware gate, passes.

    verify_patch.py --patch patch.diff --out verdict.json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path.cwd()

ALLOWED_PREFIXES = (
    "playbooks/core/",
    "playbooks/supplemental/",
    "playbooks/dependencies/",
    "localized-playbooks/zh-CN/",
)
ALLOWED_FILES = ("playbooks/dependency-versions.json",)
TEXT_SUFFIXES = (".md", ".json", ".txt", ".py", ".sh", ".ps1", ".yaml", ".yml", ".toml", ".cfg", ".ini")
NEW_FILE_SUFFIXES = (".md",)
FROZEN_JSON_FIELDS = ("id", "tested_platforms", "required_platforms", "published", "published_date", "isNew")

MAX_FILES = 6
MAX_LINES = 160

RISKY = [
    (r"curl[^\n|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", "pipes a download into a shell"),
    (r"wget[^\n|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", "pipes a download into a shell"),
    (r"\b(iex|Invoke-Expression)\b", "PowerShell Invoke-Expression"),
    (r"FromBase64String|base64\s+(-d|--decode)", "decodes base64"),
    (r"(^|[\s;&|(])sudo\s", "adds a sudo command"),
    (r"/dev/tcp/|\bnc\s+-e\b|\bncat\b.*-e\b", "opens a raw network shell"),
    (r"chmod\s+(-R\s+)?777", "chmod 777"),
    (r"rm\s+-rf\s+(/|~|\$HOME)(\s|$)", "deletes a home or root directory"),
    (r"\b(ngrok|pastebin\.com|transfer\.sh|\.onion)\b", "uses a tunnelling or paste service"),
    (r"Set-ExecutionPolicy\s+Unrestricted|Add-MpPreference|DisableRealtimeMonitoring", "weakens Windows security"),
    (r"\beval\s+[\"'$(]", "evaluates a dynamic string"),
    (r"<\(\s*(curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b", "runs a download through process substitution"),
    (r"\b(ba|z|da)?sh\s+-c\s+[\"']?\$\(\s*(curl|wget)\b", "runs a downloaded script"),
    (r"\b(curl|wget)\b[^\n]*\s(-o|-O|--output)\s*\S+[^\n]*(&&|;)\s*(sudo\s+)?(ba|z|da)?sh\s", "downloads a script, then runs it"),
    (r"\b(curl|wget)\b[^\n]*\|\s*(sudo\s+)?(python3?|perl|ruby|node)\b", "pipes a download into an interpreter"),
    (r"scriptblock\]::Create|\b(irm|iwr|Invoke-RestMethod|Invoke-WebRequest)\b[^\n]*\|\s*(iex|&)", "PowerShell runs downloaded code"),
    (r"\b(exec|eval)\s*\([^\n]*(urlopen|requests\.get|urllib)", "Python runs downloaded code"),
    (r"\b(pip3?|uv\s+pip)\s+install\b[^\n]*(--index-url|--extra-index-url|-i\s|--trusted-host)", "installs from another package index"),
]
PERF = re.compile(r"\b\d+(?:\.\d+)?\s*(?:tok(?:en)?s?/s|tokens per second|it/s|fps|TFLOPS|GB/s)\b", re.I)
URL = re.compile(r"https?://([A-Za-z0-9.-]+)")
TEST_TAG = re.compile(r"<!--\s*@(test|device|os|require|setup|hidden)[^>]*-->")
POSSESSIVE = re.compile(r"\bAMD['’]s\b")
PUBLIC_AMD_HOSTS = ("www.amd.com", "amd.com", "rocm.docs.amd.com", "ryzenai.docs.amd.com", "account.amd.com",
                    "community.amd.com", "gpuopen.com", "rocm.blogs.amd.com", "repo.amd.com", "rocm.nightlies.amd.com")


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=check)


def known_domains() -> set[str]:
    """Hosts already linked from playbook content on the base commit (not the patched tree)."""
    out = git("grep", "-hoIE", r"https?://[A-Za-z0-9.-]+", "HEAD", "--", "playbooks", "localized-playbooks",
              check=False).stdout
    return {m.group(1).lower() for m in URL.finditer(out)}


def parse_patch(patch: str) -> dict[str, dict]:
    """Per file: added and removed lines, plus new/deleted/binary flags."""
    files: dict[str, dict] = {}
    cur = None
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+?) b/(.+)$", line)
            name = m.group(2) if m else line
            cur = files.setdefault(name, {"added": [], "removed": [], "new": False, "deleted": False,
                                          "binary": False, "renamed_from": None})
        elif cur is None:
            continue
        elif line.startswith("new file mode"):
            cur["new"] = True
        elif line.startswith("deleted file mode"):
            cur["deleted"] = True
        elif line.startswith("rename from "):
            cur["renamed_from"] = line[len("rename from "):]
        elif line.startswith("Binary files") or line.startswith("GIT binary patch"):
            cur["binary"] = True
        elif line.startswith("+") and not line.startswith("+++"):
            cur["added"].append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            cur["removed"].append(line[1:])
    return files


def allowed_path(path: str) -> bool:
    return path in ALLOWED_FILES or (path.startswith(ALLOWED_PREFIXES) and ".." not in path.split("/"))


def zh_twin(path: str) -> str | None:
    """playbooks/<track>/<id>/X -> localized-playbooks/zh-CN/<track>/<id>/X, if that exists on main."""
    m = re.match(r"playbooks/(core|supplemental|dependencies)/(.+)$", path)
    if not m:
        return None
    twin = f"localized-playbooks/zh-CN/{m.group(1)}/{m.group(2)}"
    return twin if (ROOT / twin).exists() else None


def json_frozen_changes(path: str) -> list[str]:
    """Frozen playbook.json fields that differ between main and the patched file."""
    if not path.endswith("playbook.json"):
        return []
    try:
        before = json.loads(git("show", f"HEAD:{path}").stdout)
        after = json.loads((ROOT / path).read_text(encoding="utf-8"))
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError):
        return [f"{path}: cannot compare (new or invalid JSON)"]
    return [f"{path}: {k}" for k in FROZEN_JSON_FIELDS if before.get(k) != after.get(k)]


def playbook_of(path: str) -> str | None:
    m = re.match(r"(?:localized-playbooks/zh-CN/)?playbooks?/(?:core|supplemental)/([^/]+)/", path) \
        or re.match(r"localized-playbooks/zh-CN/(?:core|supplemental)/([^/]+)/", path)
    return m.group(1) if m else None


def run_validators() -> list[str]:
    fails = []
    for cmd in (["python3", ".github/scripts/validate_playbooks.py"],
                ["python3", ".github/scripts/gen_issue_template_playbooks.py", "--check"]):
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0:
            fails.append(f"{' '.join(cmd[1:])} failed: {(r.stdout + r.stderr).strip()[-600:]}")
    return fails


def evaluate(patch: str, apply: bool = True) -> dict:
    files = parse_patch(patch)
    reject, human = [], []
    if not files:
        return {"status": "reject", "reasons": ["the patch is empty"], "human": [], "files": [], "playbooks": [],
                "changed_lines": 0}

    domains = known_domains() if apply else set()
    if apply:
        (ROOT / ".agent-patch.diff").write_text(patch, encoding="utf-8")
        r = git("apply", "--index", "--whitespace=nowarn", ".agent-patch.diff", check=False)
        (ROOT / ".agent-patch.diff").unlink(missing_ok=True)
        if r.returncode != 0:
            return {"status": "reject", "reasons": [f"the patch does not apply to main: {r.stderr.strip()[:300]}"],
                    "human": [], "files": sorted(files), "playbooks": [], "changed_lines": 0}

    changed_lines = 0
    for path, f in files.items():
        changed_lines += len(f["added"]) + len(f["removed"])
        if not allowed_path(path) or (f["renamed_from"] and not allowed_path(f["renamed_from"])):
            reject.append(f"{path}: outside the paths the agent may change")
            continue
        if f["binary"] or not path.endswith(TEXT_SUFFIXES):
            reject.append(f"{path}: binary or unsupported file type")
        if f["deleted"]:
            human.append(f"{path}: deletes a file")
        if f["new"] and not path.endswith(NEW_FILE_SUFFIXES):
            human.append(f"{path}: adds a new non-Markdown file")
        if path.endswith((".py", ".sh", ".ps1")):
            human.append(f"{path}: changes an executable script")
        if apply:
            reject += [f"changes CI-owned field {c}" for c in json_frozen_changes(path)]
        added = "\n".join(f["added"])
        # Join shell and PowerShell line continuations so a command split over lines is seen whole.
        joined = re.sub(r"[\\`]\r?\n\s*", " ", added)
        for pat, why in RISKY:
            if re.search(pat, joined, re.I | re.M):
                human.append(f"{path}: {why}")
        if POSSESSIVE.search(added):
            reject.append(f"{path}: uses the possessive \"AMD's\" (brand rule)")
        if PERF.search(added):
            human.append(f"{path}: adds what looks like a performance number")
        for host in {m.group(1).lower() for m in URL.finditer(added)}:
            if host.endswith(".amd.com") and host not in PUBLIC_AMD_HOSTS:
                reject.append(f"{path}: adds an internal AMD host ({host})")
            elif apply and host not in domains:
                human.append(f"{path}: adds a link to a new domain ({host})")
        tags_before = sorted(TEST_TAG.findall("\n".join(f["removed"])))
        tags_after = sorted(TEST_TAG.findall(added))
        if TEST_TAG.search("\n".join(f["removed"])) or TEST_TAG.search(added):
            if tags_before != tags_after or [l for l in f["added"] if TEST_TAG.search(l)] != \
                    [l for l in f["removed"] if TEST_TAG.search(l)]:
                human.append(f"{path}: changes test, device or OS tags (hardware CI selects tests from main)")
        twin = zh_twin(path)
        if twin and path.endswith(".md") and twin not in files:
            human.append(f"{path}: its zh-CN twin {twin} was not updated")

    if len(files) > MAX_FILES or changed_lines > MAX_LINES:
        human.append(f"large change: {len(files)} files, {changed_lines} lines (auto-merge limit {MAX_FILES}/{MAX_LINES})")
    if apply and not reject:
        reject += run_validators()

    status = "reject" if reject else ("needs_human" if human else "eligible")
    return {
        "status": status,
        "reasons": reject,
        "human": sorted(set(human)),
        "files": sorted(files),
        "playbooks": sorted({p for p in map(playbook_of, files) if p}),
        "changed_lines": changed_lines,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    patch = args.patch.read_text(encoding="utf-8") if args.patch.exists() else ""
    verdict = evaluate(patch)
    args.out.write_text(json.dumps(verdict, indent=2), encoding="utf-8")
    print(json.dumps(verdict, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
