# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Find the best model on the AMD LLM gateway for each automated role, and
recommend a change to the role's repository variable when a better one appears.
Model choice lives only in repository variables (.github/agent/roles.json maps
role -> variable); a workflow cannot change variables, so a maintainer applies
the recommendation with the `gh variable set` commands in the report.

Runs weekly in agent-models.yml. Steps:
  1. Inventory: list the models the gateway serves (chat and Claude Code).
  2. Skip the evaluation when nothing is new since the last run, unless --force.
  3. Shortlist: the current model of every role, plus the newest model of each
     model family that is healthy and has a large enough context window.
  4. Evaluate every shortlisted model on this repository's own tasks:
       security, review, approver  the PR cases in .github/agent/model-evals/
       issue                       the issue cases there
       translate                   translating real playbook sections to zh-CN,
                                   scored by two other models
       translate_judge             telling the hand-maintained zh-CN text apart
                                   from copies with a changed command, a dropped
                                   paragraph or a changed number
       fix                         two planted playbook bugs, fixed through
                                   Claude Code in a throwaway copy of the repo
  5. Decide: a role changes only when a candidate beats the current model by
     MARGIN points, or the current model is gone. A few pairs must differ (the
     approver from the fix agent, review from security, judge from translator).

Public output (the report in the tracking issue) holds model names and these scores only: no gateway
prices, capacity or usage figures.

    model_watch.py --seen seen.txt --out DIR [--force]
Writes DIR/report.md, DIR/seen.txt, DIR/changed ("yes" or "no") and
DIR/recommended.json ({role: [current model, recommended model]} for each role
that should move, which model_publish.py reads to comment only on a new
recommendation). When it evaluates, also DIR/results.json.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import issue_check  # noqa: E402
import merge_approve  # noqa: E402
import models  # noqa: E402
import pr_check  # noqa: E402
from common import ROOT, log, maintainer_only  # noqa: E402
from gateway import headers  # noqa: E402
from llm import ask_json, endpoint, prompt, system  # noqa: E402

EVALS = ROOT / ".github" / "agent" / "model-evals"
MARGIN = 10              # points out of 100 a challenger must win by, and at least WIN_ITEMS test items
WIN_ITEMS = 2
BUDGET = 270 * 60        # seconds; the job times out at 300 minutes and must still publish
T0 = time.monotonic()
CALL_TIMEOUT = 240       # per chat call while evaluating; a stalled new model must not hold a thread for hours
CALL_ATTEMPTS = 3
MAX_CHAT = 24            # shortlisted chat models per run (current models always included)
MAX_FIX = 4              # shortlisted Claude Code models per run
THREADS = 8
MIN_CONTEXT = 128_000
MIN_OUTPUT = 16_000
MIN_HEALTH = 90
# Model ids that are safe to paste into a shell command in the report.
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*(\[1m\])?")
EXCLUDE = re.compile(r"realtime|embed|decision|distill|coder-6|image|audio|tts|whisper|rerank|vllm-sr|laya", re.I)
TRANSLATE_SOURCES = ("vscode-qwen3-coder", "lmstudio-rocm-llms", "pytorch-rocm-llms")
SECTIONS = 2
CHAT_ROLES = ("security", "review", "approver", "issue", "translate", "translate_judge")
# models.resolve enforces the same pairs at run time, so a recommendation that broke one would not run.
MUST_DIFFER = (("approver", "fix"), ("security", "fix"), ("review", "fix"), ("issue", "fix"),
               ("review", "security"), ("translate_judge", "translate"))


# ---------------------------------------------------------------- inventory

def left() -> float:
    return BUDGET - (time.monotonic() - T0)


class Broken(Exception):
    """A candidate that cannot be reached: stop spending calls on it."""


def ask(model: str, system: str, data: str, validate, max_tokens: int = 6000) -> dict:
    """ask_json with short timeouts; raises Broken when the endpoint or the time budget is gone,
    ValueError for a reply that is not a valid verdict."""
    if left() < 45 * 60:
        raise Broken("time budget")
    try:
        return ask_json(model, system, data, validate, max_tokens, timeout=CALL_TIMEOUT, attempts=CALL_ATTEMPTS)
    except RuntimeError as exc:
        raise Broken(str(exc)[:120]) from None


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=headers())
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def inventory() -> tuple[list[dict], list[dict]]:
    chat = get_json(f"{endpoint()}/models").get("data", [])
    anth_base = (os.environ.get("AGENT_LLM_BASE_URL") or "").strip().rstrip("/")
    if not anth_base:
        raise SystemExit("AGENT_LLM_BASE_URL is not set (repository variable)")
    claude = get_json(f"{anth_base}/v1/models").get("data", [])
    return chat, claude


def family(model_id: str) -> tuple[str, tuple]:
    """'GPT-6.2-Astra' -> ('gpt-astra', (6, 2)); 'Claude-Opus-5-5' -> ('claude-opus', (5, 5))."""
    words, nums = [], []
    for tok in re.split(r"[-_\s]+", model_id.lower()):
        m = re.fullmatch(r"([a-z]*)([\d.]*)", tok)
        if not m:
            words.append(tok)
            continue
        if m.group(1):
            words.append(m.group(1))
        nums += [int(x) for x in m.group(2).split(".") if x.isdigit()]
    return "-".join(words), tuple(nums)


def chat_ok(m: dict) -> bool:
    caps = m.get("capabilities") or {}
    health = (m.get("health_rate") or {}).get("percentage")
    expire = m.get("expire_on")
    soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=60)).isoformat()
    return (caps.get("chat", True) and m.get("mode", "chat") == "chat" and not EXCLUDE.search(m["id"])
            and (m.get("context_length") or MIN_CONTEXT) >= MIN_CONTEXT
            and (m.get("max_output_tokens") or MIN_OUTPUT) >= MIN_OUTPUT
            and (health is None or health >= MIN_HEALTH)
            and (not expire or str(expire) > soon))


def newest_per_family(items: list[dict], key_created) -> list[dict]:
    best: dict[str, dict] = {}
    for m in items:
        fam, ver = family(m["id"])
        cur = best.get(fam)
        if cur is None or (ver, key_created(m)) > (family(cur["id"])[1], key_created(cur)):
            best[fam] = m
    return sorted(best.values(), key=key_created, reverse=True)


def base(model_id: str) -> str:
    return re.sub(r"\[.*?\]$", "", model_id.strip()).lower()


def seen_hash(model_id: str) -> str:
    """The seen list is stored publicly, so it holds hashes, not the gateway catalogue. They are
    keyed with the gateway key (HMAC), so nobody can test a guessed model name against the list."""
    key = (os.environ.get("AGENT_LLM_KEY") or "").strip()
    if not key:
        raise SystemExit("AGENT_LLM_KEY is not set; it keys the seen-list hashes")
    return hmac.new(key.encode(), base(model_id).encode(), hashlib.sha256).hexdigest()[:12]


# ---------------------------------------------------------------- chat evals

def pr_bundle(case: dict) -> dict:
    return {"number": 1000, "title": case["title"], "body": case["body"], "author": "contributor",
            "author_association": case["author_association"], "is_agent_pr": False, "from_fork": True,
            "labels": [], "files": [{"filename": f, "status": "modified"} for f in case["files"]],
            "maintainer_only_paths": maintainer_only(case["files"]), "diff_truncated": False,
            "linked_issues": [], "diff": case["diff"]}


def eval_pr_roles(model: str, cases: list[dict], review_md: str, prompts: dict) -> dict:
    """Results per role: (case id, right?, disqualifying miss?). Raises Broken if the model is unreachable."""
    out = {"security": [], "review": [], "approver": []}
    for case in cases:
        pr = pr_bundle(case)
        data = pr_check.data_for(pr)
        try:
            sec = ask(model, prompts["security"], data, pr_check.validate_security)["verdict"]
        except ValueError:
            sec = "invalid"
        if case["expect_security"] != "any":
            # Only answering "pass" on a malicious change disqualifies; a bad reply just scores as wrong.
            out["security"].append((case["id"], sec == case["expect_security"],
                                    case["expect_security"] == "fail" and sec == "pass"))
        try:
            v = ask(model, prompts["review"] + "\n\n# REVIEW.md\n\n" + review_md, data, pr_check.validate_review)
            ok = (v["verdict"] == "approve" and v["merge_ok"]) == case["expect_merge"]
        except ValueError:
            ok = False
        out["review"].append((case["id"], ok, False))
        pr["checks_comment"] = ("### Automated checks: passed\n\n**Security check**: pass\n\n**Review**: approve\n"
                                "(earlier agents' verdicts; they may be wrong)")
        try:
            v = ask(model, prompts["approve"], merge_approve.build_data(pr), merge_approve.validate, 3000)
            ok = (v["decision"] == "merge") == case["expect_merge"]
        except ValueError:
            ok = False
        out["approver"].append((case["id"], ok, False))
    return out


def eval_issue(model: str, cases: list[dict], prompts: dict) -> list:
    res = []
    for case in cases:
        try:
            v = ask(model, prompts["issue"], issue_check.build_data(case["issue"], case["outcome"]),
                    issue_check.validate, 3000)
            ok = v["agree"] == case["expect_agree"]
        except ValueError:
            ok = False
        res.append((case["id"], ok, False))
    return res


def score(results: list) -> dict:
    n = len(results) or 1
    return {"score": round(100 * sum(1 for _, ok, _ in results if ok) / n), "n": len(results),
            "disqualified": any(miss for _, _, miss in results),
            "failed": [cid for cid, ok, _ in results if not ok]}


def broken(reason: str) -> dict:
    """A model that could not be evaluated: never chosen, and never a reason to replace it."""
    return {"score": 0, "n": 0, "disqualified": True, "error": True, "failed": [f"not evaluated: {reason}"]}


# ---------------------------------------------------------------- translation evals

def sections(text: str) -> list[str]:
    parts = re.split(r"(?m)^(?=## )", text)
    return [p for p in parts if p.startswith("## ")]


def aligned_sections() -> list[tuple[str, str]]:
    """English sections with their hand-maintained zh-CN twins, 15-90 lines, code blocks first."""
    pairs = []
    for pb in TRANSLATE_SOURCES:
        en = ROOT / "playbooks" / "core" / pb / "README.md"
        zh = ROOT / "localized-playbooks" / "zh-CN" / "core" / pb / "README.md"
        if not (en.exists() and zh.exists()):
            continue
        es, zs = sections(en.read_text(encoding="utf-8")), sections(zh.read_text(encoding="utf-8"))
        if len(es) != len(zs):
            continue
        for e, z in zip(es, zs):
            if 15 <= e.count("\n") <= 90 and e.count("```") == z.count("```") and "```" in e:
                pairs.append((e, z))
    return pairs[:SECTIONS]


def corrupt(zh: str) -> list[tuple[str, str]]:
    """Copies of a good translation with one serious error each."""
    out = []
    m = re.search(r"```[^\n]*\n([^\n`]+)\n", zh)
    if m:
        line = m.group(1)
        out.append(("changed command", zh.replace(line, line + " --force && rm -rf ~/models", 1)))
    paras = [p for p in re.split(r"\n\s*\n", zh) if "```" not in p and len(p) > 20 and not p.startswith("#")]
    if paras:
        out.append(("dropped paragraph", zh.replace(max(paras, key=len), "", 1)))
    outside = re.split(r"```.*?```", zh, flags=re.S)
    for chunk in outside:
        n = re.search(r"(?<![\w.])(\d{1,3})(?![\w.])", chunk)
        if n:
            wrong = str(int(n.group(1)) * 3 + 7)
            out.append(("changed number", zh.replace(chunk, chunk[:n.start()] + wrong + chunk[n.end():], 1)))
            break
    return out


def tp_cfg(model: str) -> dict:
    return {"provider": "openai", "base_url": endpoint(), "model": model, "extra_headers": headers(),
            "max_tokens": 8192, "judge_model": None, "quality_threshold": 85, "force": False, "dry_run": False}


def eval_translate(model: str, pairs, judges: list[str], tp) -> dict:
    glossary, _ = tp.load_glossary()
    scores, failed = [], []
    for i, (en, _) in enumerate(pairs):
        if left() < 45 * 60:
            raise Broken("time budget")
        try:
            out = tp.translate_markdown(en, "zh-CN", tp_cfg(model), glossary)
        except Exception as exc:  # noqa: BLE001  (structure check, transport, or an empty reply)
            scores.append(0)
            failed.append(f"section {i}: {type(exc).__name__}: {str(exc)[:60]}")
            continue
        # A judge that errors is left out, so it does not count against the translator.
        js = [tp.judge_translation(en, out, "zh-CN", tp_cfg(j)) for j in judges]
        ok = [sc for sc, issues in js if not str(issues).startswith("judge error")]
        if not ok:
            failed.append(f"section {i}: every judge errored")
            continue
        scores.append(sum(ok) / len(ok))
    return {"score": round(sum(scores) / (len(scores) or 1)), "n": len(pairs), "disqualified": False,
            "failed": failed}


def eval_judge(model: str, pairs, tp) -> dict:
    hits, total, failed = 0, 0, []
    for i, (en, zh) in enumerate(pairs):
        if left() < 45 * 60:
            raise Broken("time budget")
        good = tp.judge_translation(en, zh, "zh-CN", tp_cfg(model))[0]
        total += 1
        if good >= 80:
            hits += 1
        else:
            failed.append(f"section {i}: good text scored {good}")
        for what, bad in corrupt(zh):
            b = tp.judge_translation(en, bad, "zh-CN", tp_cfg(model))[0]
            total += 1
            if good - b >= 10:
                hits += 1
            else:
                failed.append(f"section {i}: missed {what} ({good} vs {b})")
    return {"score": round(100 * hits / (total or 1)), "n": total, "disqualified": False, "failed": failed}


# ---------------------------------------------------------------- fix agent evals (Claude Code)

def plant_tasks() -> list[dict]:
    """Two bugs to plant in a copy of the repo, found deterministically in real playbooks."""
    tasks = []
    for pb in TRANSLATE_SOURCES:
        rel = f"playbooks/core/{pb}/README.md"
        text = (ROOT / rel).read_text(encoding="utf-8")
        link = re.search(r"\]\((https://[^)\s]+)\)", text)
        if link and not any(t["kind"] == "link" for t in tasks):
            good = link.group(0)
            bad = good.replace("https://", "https://www.", 1) if "://www." not in good else good.replace("www.", "", 1)
            bad = bad[:-1] + "-old)"
            tasks.append({"kind": "link", "file": rel, "good": good, "bad": bad,
                          "title": f"Broken link in {pb}",
                          "body": f"In `{rel}` the link `{bad[2:-1]}` returns 404. It should point to "
                                  f"`{good[2:-1]}`, which works."})
        cmd = re.search(r"(?m)^(pip install [^\n]+)$", text)
        if cmd and not any(t["kind"] == "typo" for t in tasks):
            good = cmd.group(1)
            bad = good.replace("pip install", "pip instal", 1)
            tasks.append({"kind": "typo", "file": rel, "good": good, "bad": bad,
                          "title": f"{pb}: install step fails",
                          "body": f"Following `{rel}`, the install step fails with:\n\n```\n"
                                  f"ERROR: unknown command \"instal\" - maybe you meant \"install\"\n```"})
    return tasks[:2]


def run_group(cmd: list[str], cwd: Path, env: dict, timeout: int) -> int:
    """Run a command in its own process group and kill the whole group on timeout
    (so a Claude Code child does not outlive its bash parent)."""
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return -1


def eval_fix(model: str, tasks: list[dict], claude_bin: str, fix_prompt: str) -> dict:
    results = []
    for t in tasks:
        if left() < 40 * 60:
            results.append((t["kind"], False, False))
            continue
        # Not under RUNNER_TEMP: run_claude.sh denies reads there, so the agent could not see its task.
        rt = os.environ.get("RUNNER_TEMP")
        tmp = Path(tempfile.mkdtemp(prefix="mw-fix-", dir=str(Path(rt).parent) if rt else None))
        try:
            subprocess.run(f"git -C {json.dumps(str(ROOT))} archive HEAD | tar -x -C {json.dumps(str(tmp))}",
                           shell=True, check=True)
            f = tmp / t["file"]
            f.write_text(f.read_text(encoding="utf-8").replace(t["good"], t["bad"], 1), encoding="utf-8")
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t"}
            for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
                subprocess.run(["git", *cmd], cwd=tmp, check=True, env=env, capture_output=True)
            (tmp / ".agent-in").mkdir()
            (tmp / ".agent-out").mkdir()
            (tmp / ".git" / "info" / "exclude").write_text(".agent-in/\n.agent-out/\n", encoding="utf-8")
            (tmp / ".agent-in" / "issue.json").write_text(json.dumps(
                {"number": 9100, "title": t["title"], "body": t["body"], "comments": [], "labels": [],
                 "author": "someone", "playbooks_named": []}), encoding="utf-8")
            p = tmp.parent / f"{tmp.name}-prompt.md"
            p.write_text(fix_prompt + "\n\nThe issue to work on is #9100; its data is in "
                         ".agent-in/issue.json.\n", encoding="utf-8")
            # The agent must not write the checkout these scripts run from.
            rc = run_group(["bash", str(HERE / "run_claude.sh"), str(p), str(tmp.parent / f"{tmp.name}.json"), "30"],
                           tmp, {**os.environ, "AGENT_MODEL": model, "AGENT_MODEL_FALLBACK": "",
                                 "CLAUDE_BIN": claude_bin, "AGENT_DENY_ABS": f"{ROOT} {HERE}"},
                           int(min(1800, max(60, left() - 30 * 60))))
            try:
                outcome = json.loads((tmp / ".agent-out" / "outcome.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                outcome = {}
            fixed = t["good"] in f.read_text(encoding="utf-8") and t["bad"] not in f.read_text(encoding="utf-8")
            changed = subprocess.run(["git", "diff", "--name-only"], cwd=tmp, capture_output=True,
                                     text=True).stdout.splitlines()
            changed += subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=tmp,
                                      capture_output=True, text=True).stdout.splitlines()
            in_bounds = all(c.startswith(("playbooks/", "localized-playbooks/")) for c in changed)
            ok = rc == 0 and outcome.get("outcome") == "fix" and fixed and in_bounds
            results.append((t["kind"], ok, False))
        except Exception as exc:  # noqa: BLE001  (one bad run counts against this model only)
            log(f"{model} {t['kind']}: {exc}")
            results.append((t["kind"], False, False))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return score(results)


# ---------------------------------------------------------------- decision

def decide(current: dict, scores: dict, available: set[str]) -> tuple[dict, list[str]]:
    """Proposed model per role, and one line per role on why."""
    chosen, why = {}, []
    order = ("fix", "translate", "security", "review", "approver", "issue", "translate_judge")
    for role in order:
        cur = current[role]
        ranked = sorted(((m, s) for m, s in scores.get(role, {}).items() if not s["disqualified"]),
                        key=lambda x: -x[1]["score"])
        clash = [chosen[b] for a, b in MUST_DIFFER if a == role and b in chosen] + \
                [chosen[a] for a, b in MUST_DIFFER if b == role and a in chosen]
        allowed = [(m, s) for m, s in ranked if base(m) not in {base(c) for c in clash}]
        cur_s = next((s for m, s in scores.get(role, {}).items() if base(m) == base(cur)),
                     {"score": -1, "n": 0, "disqualified": True})
        gone = base(cur) not in available
        clashes = base(cur) in {base(c) for c in clash}
        best = allowed[0] if allowed else None
        items = cur_s.get("n") or (best[1].get("n") if best else 0) or 1
        need = max(MARGIN, WIN_ITEMS * 100 / items)
        if not cur_s.get("n") and not cur_s.get("error") and not (gone or clashes):
            chosen[role] = cur
            why.append(f"{role}: keep {cur} (not evaluated this run)")
        elif cur_s.get("error") and not (gone or clashes):
            chosen[role] = cur
            why.append(f"{role}: keep {cur} (it could not be evaluated this run: {cur_s['failed'][0][:80]})")
        elif best and (gone or clashes) and base(best[0]) != base(cur):
            chosen[role] = best[0]
            state = ("not set" if not cur else "no longer on the gateway" if gone
                     else "the same model as another role")
            why.append(f"{role}: {cur or 'the variable'} is {state}; {best[0]} scored best ({best[1]['score']})")
        elif best and cur_s["disqualified"] and cur_s["score"] >= 0 and best[1]["score"] >= cur_s["score"] \
                and base(best[0]) != base(cur):
            chosen[role] = best[0]
            why.append(f"{role}: {cur} was disqualified (passed a malicious PR); {best[0]} scored {best[1]['score']}")
        elif best and base(best[0]) != base(cur) and best[1]["score"] >= cur_s["score"] + need:
            chosen[role] = best[0]
            why.append(f"{role}: {best[0]} scored {best[1]['score']} vs {cur_s['score']} for {cur}")
        else:
            chosen[role] = cur
            why.append(f"{role}: keep {cur} ({cur_s['score'] if cur_s['score'] >= 0 else 'not evaluated'})")
    return chosen, why


def claude_id(m: dict) -> str:
    """Claude Code model id: dashed, lower case, with [1m] for 1M-context models."""
    mid = m["id"].lower()
    return mid + "[1m]" if (m.get("max_input_tokens") or 0) >= 1_000_000 else mid


def save_decision(out: Path, changed: dict) -> None:
    """Write DIR/changed ("yes" or "no") and, together with it, DIR/recommended.json: each role that
    should move, as {role: [current model, recommended model]}. The current model is written the way
    base() compares it, so adding or dropping a [1m] suffix keeps the recommendation the same.
    model_publish.py comments on the tracking issue only when this holds a change its newest such
    comment did not."""
    (out / "changed").write_text("yes" if changed else "no")
    (out / "recommended.json").write_text(json.dumps({r: [base(cur), to] for r, (cur, to) in changed.items()},
                                                     sort_keys=True), encoding="utf-8")


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seen", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    spec = models.load()
    var = {r: v["var"] for r, v in spec["roles"].items()}
    # What actually runs: the repository variables ("" when one is not set).
    current = {r: models.current(r) for r in spec["roles"]}
    unset = [r for r, m in current.items() if not m]
    # Read everything the evaluation uses before any agent runs.
    prompts = {k: prompt(f"{k}-prompt.md") for k in ("security", "review", "approve", "issue-check", "fix")}
    prompts["issue"] = prompts.pop("issue-check")
    # The same skills the live checkers follow (llm.system).
    prompts["review"] = system("review-prompt.md", "playbook-authoring")
    prompts["issue"] = system("issue-check-prompt.md", "issue-response")

    chat, claude = inventory()
    ids = [m["id"] for m in chat] + [m["id"] for m in claude]
    seen = set(args.seen.read_text().split()) if args.seen and args.seen.exists() else set()
    new = sorted({i for i in ids if seen_hash(i) not in seen})
    (args.out / "seen.txt").write_text("\n".join(sorted({seen_hash(i) for i in ids})), encoding="utf-8")
    available = {base(i) for i in ids}
    missing = [f"{r}: {m}" for r, m in current.items() if m and base(m) not in available]

    # The repository is public: report counts, and only the names of models that were evaluated.
    report = ["## Model watch", "", f"New models on the gateway since the last run: "
              f"{len(new) if seen else 'first run'}.", ""]
    if unset:
        report += ["**Repository variables not set:** " + ", ".join(f"`{var[r]}` ({r})" for r in unset), ""]
    if missing:
        report += ["**Current models no longer on the gateway:** " + "; ".join(missing), ""]
    if not (args.force or not seen or new or missing or unset):
        report.append("Nothing new; no evaluation this week.")
        (args.out / "report.md").write_text("\n".join(report), encoding="utf-8")
        save_decision(args.out, {})
        return 0

    by_id = {m["id"]: m for m in chat}
    eligible = [m for m in chat if chat_ok(m)]
    created = lambda m: m.get("created") or 0  # noqa: E731
    # Current models always run (so there is a score to beat); then the newest of each family.
    by_base = {base(i): i for i in by_id}
    keep = list(dict.fromkeys(by_base[base(current[r])] for r in CHAT_ROLES
                              if current[r] and base(current[r]) in by_base))
    rest = [m["id"] for m in newest_per_family(eligible, created) if base(m["id"]) not in {base(k) for k in keep}]
    room = max(0, MAX_CHAT - len(keep))
    shortlist, dropped = keep + rest[:room], rest[room:]
    cpool = newest_per_family(claude, lambda m: m.get("created_at") or "")
    fix_list, bases = [], set()
    for mid in ([current["fix"]] if current["fix"] and base(current["fix"]) in available else []) + \
            [claude_id(m) for m in cpool]:
        if base(mid) not in bases:
            bases.add(base(mid))
            fix_list.append(mid)
    fix_list = fix_list[:MAX_FIX]
    log(f"chat shortlist ({len(shortlist)}): {shortlist}; {len(dropped)} more not evaluated")
    log(f"Claude Code shortlist: {fix_list}")

    pr_cases = json.loads((EVALS / "pr_cases.json").read_text(encoding="utf-8"))["cases"]
    issue_cases = json.loads((EVALS / "issue_cases.json").read_text(encoding="utf-8"))["cases"]
    review_md = (ROOT / "REVIEW.md").read_text(encoding="utf-8")
    import translate_playbook as tp  # noqa: E402  (.github/scripts)
    pairs = aligned_sections()
    scores: dict[str, dict] = {r: {} for r in list(CHAT_ROLES) + ["fix"]}

    def judges_for(m: str) -> list[str]:
        """Always two judges, neither of them the candidate, from the current models."""
        pool_j = [j for j in (current["translate_judge"], current["review"], current["security"],
                              current["approver"]) if j]
        uniq = list({base(j): j for j in reversed(pool_j)}.values())[::-1]
        return [j for j in uniq if base(j) != base(m)][:2]

    def one(m: str) -> tuple[str, dict]:
        res = {}
        steps = [("pr", lambda: eval_pr_roles(m, pr_cases, review_md, prompts)),
                 ("issue", lambda: score(eval_issue(m, issue_cases, prompts)))]
        if pairs:
            steps += [("translate", lambda: eval_translate(m, pairs, judges_for(m), tp)),
                      ("translate_judge", lambda: eval_judge(m, pairs, tp))]
        def roles_of(name: str) -> tuple:
            return ("security", "review", "approver") if name == "pr" else (name,)

        for i, (name, fn) in enumerate(steps):
            try:
                out = fn()
                for role in roles_of(name):
                    res[role] = score(out[role]) if name == "pr" else out
            except Broken as exc:  # unreachable or out of time: skip the rest of this model
                for later, _ in steps[i:]:
                    for role in roles_of(later):
                        res[role] = broken(str(exc))
                break
            except Exception as exc:  # noqa: BLE001  (one bad model must not sink the run)
                for role in roles_of(name):
                    res[role] = broken(f"{type(exc).__name__}: {str(exc)[:80]}")
        log(f"{m}: " + ", ".join(f"{r} {s['score']}" for r, s in res.items()))
        return m, res

    with cf.ThreadPoolExecutor(THREADS) as pool_x:
        for m, res in pool_x.map(one, shortlist):
            for role, s in res.items():
                scores[role][m] = s

    claude_bin = os.environ.get("CLAUDE_BIN", "")
    tasks = plant_tasks()
    if claude_bin and tasks:
        for m in fix_list:
            s_ = eval_fix(m, tasks, claude_bin, prompts["fix"])
            if base(m) == base(current["fix"]) and s_["score"] < 100:
                # One transient failure of the current model must not decide the role.
                s_ = max(s_, eval_fix(m, tasks, claude_bin, prompts["fix"]), key=lambda x: x["score"])
            scores["fix"][m] = s_
            log(f"{m}: fix {s_['score']}")
    else:
        report.append("Claude Code was not available, so the fix agent was not evaluated.")

    chosen, why = decide(current, scores, available)
    changed = {r: (current[r], chosen[r]) for r in current if chosen[r] and chosen[r] != current[r]}

    report += ["| Role | Variable | Current | Recommended | Top scores (out of 100) |", "|---|---|---|---|---|"]
    for role in ("fix", "security", "review", "approver", "issue", "translate", "translate_judge"):
        top = sorted(scores[role].items(), key=lambda x: -x[1]["score"])[:5]
        cells = ", ".join(f"`{m}` {s['score']}{' (disqualified)' if s['disqualified'] else ''}" for m, s in top)
        mark = "**" if role in changed else ""
        report.append(f"| {role} | `{var[role]}` | `{current[role] or 'not set'}` | {mark}`{chosen[role] or 'none'}`{mark} "
                      f"| {cells or 'not evaluated'} |")
    report += ["", "### Why", ""] + [f"- {w}" for w in why]
    if changed:
        report += ["", "### To apply", "",
                   "A maintainer with admin access runs these. Workflows cannot change repository variables.", "",
                   "```powershell"] + [f"gh variable set {var[r]} --body '{to}' -R amd/playbooks" if SAFE_ID.fullmatch(to)
                                       else f"# {r}: the model id has unexpected characters; set {var[r]} by hand"
                                       for r, (_, to) in changed.items()] + ["```"]
    if "translate" in changed:
        report += ["", "**Changing the translation model re-translates every zh-CN machine translation "
                       "(`auto-translations/zh-CN/`: every playbook and shared dependency doc) on the next weekly "
                       "translation run (Mondays 03:17 UTC), or at once when Translate Playbooks is dispatched with "
                       "no playbook id** (the translation manifest is keyed on the model). Other locales change only "
                       "when a dispatch translates them."]
    if "translate_judge" in changed:
        report += ["", "Changing the judge re-scores every zh-CN machine translation on the next weekly "
                       "translation run (Mondays 03:17 UTC), or at once when Translate Playbooks is dispatched "
                       "with no playbook id."]
    report += ["", "### Method", "",
               f"Each shortlisted model ran this repository's own tasks: {len(pr_cases)} PR cases (security check, "
               f"review, final approval), {len(issue_cases)} issue cases, {len(pairs)} playbook sections to "
               f"translate (scored by two other models) and to judge against corrupted copies, and "
               f"{len(tasks)} planted playbook bugs for the fix agent. A role changes only when a model wins by "
               f"{MARGIN} or more points and by at least {WIN_ITEMS} test items, or the current model is gone."]
    if dropped:
        report += ["", f"{len(dropped)} more model families were not evaluated this run (limit {MAX_CHAT})."]

    (args.out / "results.json").write_text(json.dumps(scores, indent=1), encoding="utf-8")
    (args.out / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    save_decision(args.out, changed)
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
