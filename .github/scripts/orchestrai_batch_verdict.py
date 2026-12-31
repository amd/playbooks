#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
"""
Resolve every playbook of one OrchestrAI batch
==============================================
The batch job waits until its run has ended; this reads the run and its results
once for the whole batch (orchestrai_verdict.py), judges each playbook, writes
its test-results/<playbook>/summary.json, a per-playbook table to the job
summary and test-results/batch.json, and fails when a REQUIRED playbook did not
pass. A batch with no required playbook (e.g. a device being brought up) fails
when any playbook did not pass; the workflow marks such jobs continue-on-error,
so they show red without failing the run.

A playbook whose result could not be read is a REPORTING_ERROR: it fails the
gate as any other that did not pass, and is never run again for it.

Batch members are keys (orchestrai_keys.py): "<id>" for English, "<locale>/<id>"
for a localized playbook; rows and test-results/ directories use them too. A
localized member listed under "covered" ran nothing of its own: it executes
exactly what its English member does, so its row reports the English result.

Env:
    BATCH_JSON   {"batch_id", "label", "platform", "arch", "playbooks": [...],
                  "required": [...], "covered": {localized key: English key}}
    RUN_ID       the batch's OrchestrAI run; empty when none was started
    START_UNCONFIRMED  "true" when the start got no definite answer
    ORCHESTRAI_V2_*    the CI API (needs id-token: write, and results:read)
    RUN_URL      optional OrchestrAI run link, shown when a playbook has none of its own
    JOB_URL      optional link to this batch's GitHub job (the configuration table links to it)
Exit: 1 when the batch failed as above, else 0.

--retryable FILE lists the playbooks that may be rerun: NOT_RUN/INTERRUPTED
with a cause in orchestrai_verdict.RETRY_CAUSES (the playbook provably never
executed). The workflow also requires the first run to have ended.

Retry: with RETRY_OF=<first attempt's batch.json>, BATCH_JSON lists only the
playbooks being retried; their new results replace the first attempt's in
batch.json, marked with the attempt and the first outcome, and the first
attempt's files move to <playbook>-attempt1/. A retry whose own result could not
be read replaces nothing. DEFER_EXIT=1 records results without failing;
orchestrai_batch_verdict.py --exit-code then decides the job from the final
batch.json.

orchestrai_batch_verdict.py --merge DIR reads every batch.json under DIR (the
downloaded batch artifacts) and reports each system (device + OS) as PASS, FAIL,
NOT RUN or REPORTING ERROR: a device x OS grid and one annotation per system on
the run page, then every playbook's row. With EXPECTED_BATCHES (the batch
matrix), a batch that uploaded no batch.json is reported as NO RESULTS rather
than left out.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import orchestrai_trigger as trigger
import orchestrai_verdict as verdicts
from orchestrai_keys import group_id, split_key
from orchestrai_verdict import INFRA_STATUSES, REPORTING_ERROR, RETRY_CAUSES

ICON = {"PASSED": "✅", "FAILED": "❌", "NOT_RUN": "⚠️", "INTERRUPTED": "⚠️", REPORTING_ERROR: "❔"}
SYSTEM_ICON = {"PASS": "✅", "FAIL": "❌", "NOT RUN": "⚠️", "REPORTING ERROR": "❔", "NO RESULTS": "⚠️"}
SYSTEM_LEVEL = {"PASS": "notice", "FAIL": "error", "NOT RUN": "warning", "REPORTING ERROR": "error"}


def judge(batch):
    """({key: Verdict}, the Portal's address) for the batch's playbooks, from
    one reading of its run. Whatever goes wrong, every playbook gets a verdict:
    one that is missing would be left out of every report."""
    portal_url, groups = "", {key: group_id(key) for key in batch["playbooks"]}
    try:
        cp = trigger.control_plane()
        portal_url = cp["portal_url"]
        evidence = verdicts.read_evidence(cp, os.environ.get("RUN_ID", ""), groups.values(),
                                          unconfirmed=os.environ.get("START_UNCONFIRMED") == "true")
        return {key: verdicts.resolve(group, evidence) for key, group in groups.items()}, portal_url
    except Exception as exc:  # noqa: BLE001
        print(f"::error::the results could not be resolved: {type(exc).__name__}: {exc}")
        broken = verdicts.Verdict(REPORTING_ERROR, verdicts.CAUSE_VERDICT_ERROR,
                                  f"the verdict step failed: {type(exc).__name__}: {exc}")
        return dict.fromkeys(groups, broken), portal_url


def make_row(key, batch, verdict, portal_url):
    """The playbook's row in batch.json."""
    locale, playbook_id = split_key(key)
    return {"playbook": key, "playbook_id": playbook_id, "platform": batch["platform"],
            "arch": batch["arch"], "attempt": 1,
            "job_url": os.environ.get("JOB_URL", ""), "run_url": os.environ.get("RUN_URL", ""),
            "batch_run_url": os.environ.get("RUN_URL", ""),
            "test_url": verdicts.test_url(portal_url, os.environ.get("RUN_ID", ""), verdict),
            "batch_id": batch["batch_id"], "label": batch.get("label") or batch["batch_id"],
            "locale": locale, "required": key in batch["required"],
            "outcome": verdict.outcome, "rc": {"PASSED": 0, "FAILED": 1}.get(verdict.outcome, 2),
            "rp_url": "", "reason": verdict.reason, "cause": verdict.cause,
            "flaky": any(test.get("flaky") is True for test in verdict.tests)}


def write_summary(key, batch, verdict, out_dir):
    """The playbook's test-results/<key>/summary.json."""
    dest = out_dir / key
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    (dest / "summary.json").write_text(
        json.dumps(verdicts.make_summary(split_key(key)[1], batch["platform"], verdict), indent=2),
        encoding="utf-8")


def retry_note(r):
    if r.get("covered_by"):
        return f" (same tests as `{r['covered_by']}`, not run again)"
    flaky = " (flaky: passed after an earlier attempt failed)" if r.get("flaky") else ""
    if r.get("attempt", 1) < 2:
        return flaky
    return f"{flaky} (retry {r['attempt'] - 1}; first: {r.get('first_outcome', '?')})"


def retryable(r):
    """Rerun automatically only a playbook that provably never executed. A
    covered row ran nothing itself: retrying its English playbook retries it."""
    return (not r.get("covered_by") and r["outcome"] in INFRA_STATUSES
            and r.get("cause") in RETRY_CAUSES)


def with_covered(rows, batch):
    """rows, plus a row for each covered localized member that reports its
    English member's result (that member ran exactly the same tests). Built
    from the final rows, so a retried English playbook's new result counts."""
    rows = [r for r in rows if not r.get("covered_by")]
    by_key = {r["playbook"]: r for r in rows}
    for key, english in (batch.get("covered") or {}).items():
        locale, playbook_id = split_key(key)
        source = by_key.get(english)
        row = dict(source) if source else {
            "platform": batch["platform"], "arch": batch["arch"], "attempt": 1,
            "job_url": os.environ.get("JOB_URL", ""), "run_url": os.environ.get("RUN_URL", ""),
            "batch_run_url": os.environ.get("RUN_URL", ""), "batch_id": batch["batch_id"],
            "label": batch.get("label") or batch["batch_id"], "outcome": REPORTING_ERROR, "rc": 2,
            "rp_url": "", "reason": f"no result for {english}, whose tests it shares",
            "cause": ""}
        row.update(playbook=key, playbook_id=playbook_id, locale=locale, covered_by=english,
                   required=key in batch.get("required", []))
        rows.append(row)
    return rows


def batch_failed(rows, batch):
    """Required playbooks that did not pass; with nothing required, any that did not."""
    pool = [r for r in rows if r["required"]] if batch["required"] else rows
    return [r["playbook"] for r in pool if r["outcome"] != "PASSED"]


def table(rows, run_url=""):
    lines = ["| Playbook | Required | Result | Results |", "|---|---|---|---|"]
    for r in rows:
        link = r.get("test_url") or r["rp_url"] or run_url
        note = (f" — {r['reason']}" if r["reason"] else "") + retry_note(r)
        lines.append(f"| `{r['playbook']}` | {'✦' if r['required'] else ''} | "
                     f"{ICON.get(r['outcome'], '❌')} {r['outcome']}{note} | "
                     f"{f'[View]({link})' if link else ''} |")
    return "\n".join(lines)


def system_status(rows):
    """PASS when every playbook passed; NOT RUN when the rest are infrastructure
    (NOT_RUN/INTERRUPTED); REPORTING ERROR when nothing failed and some results
    could not be read; FAIL for anything else, ERROR or an unknown status too."""
    outcomes = {r["outcome"] for r in rows}
    if outcomes == {"PASSED"}:
        return "PASS"
    if not outcomes <= {"PASSED", REPORTING_ERROR, *INFRA_STATUSES}:
        return "FAIL"
    return "REPORTING ERROR" if REPORTING_ERROR in outcomes else "NOT RUN"


def by_configuration(rows):
    """Playbooks x configurations: each cell links its result to the batch's job
    and to its OrchestrAI test; each column header links the configuration's run."""
    configs = {}
    for r in rows:  # the batch's own run, not a retry's (that holds only the retried subset)
        configs.setdefault(r.get("label") or r["batch_id"], r.get("batch_run_url") or r.get("run_url", ""))
    labels = sorted(configs)
    cells = {(r["playbook"], r.get("label") or r["batch_id"]): r for r in rows}
    def header(label):
        return f"{label}<br>[live results]({configs[label]})" if configs[label] else label
    def cell(r):
        if not r:
            return "—"
        status = f"[{r['outcome']}]({r['job_url']})" if r.get("job_url") else r["outcome"]
        links = (f" · [test]({r['test_url']})" if r.get("test_url") else "") + (
            f" · [ReportPortal]({r['rp_url']})" if r.get("rp_url") else "")
        retry_run = (f" · [retry run]({r['run_url']})"
                     if r.get("attempt", 1) > 1 and r.get("run_url") and not r.get("covered_by") else "")
        return (f"{ICON.get(r['outcome'], '❌')} {status}{links}{retry_run}"
                f"{' ✦' if r.get('required') else ''}{retry_note(r)}")
    out = ["## OrchestrAI playbooks by configuration", "",
           "Result links open the batch's GitHub job; test links open the playbook's result "
           "in OrchestrAI. ✦ = required. REPORTING_ERROR = its result could not be read, which "
           "says nothing about the playbook. A localized playbook that runs exactly "
           "the same tests as its English version is not run again and shows the English "
           "result.", "",
           "| Playbook | " + " | ".join(header(l) for l in labels) + " |",
           "|---|" + "---|" * len(labels)]
    for pb in sorted({r["playbook"] for r in rows}):
        out.append(f"| `{pb}` | " + " | ".join(cell(cells.get((pb, l))) for l in labels) + " |")
    return "\n".join(out) + "\n"


def merge(root):
    rows = [r for f in sorted(Path(root).rglob("batch.json")) for r in json.loads(f.read_text())]
    systems = {}
    for r in rows:
        systems.setdefault(r.get("label") or r["batch_id"], []).append(r)
    expected = json.loads(os.environ.get("EXPECTED_BATCHES") or "[]")
    missing = [b for b in expected if (b.get("label") or b["batch_id"]) not in systems]
    platforms = sorted({r["platform"] for r in rows} | {b["platform"] for b in missing})
    grid = {}
    def place(label, platform, cell):
        grid.setdefault(label.replace(f" · {platform.capitalize()}", ""), {})[platform] = cell
    for label, group in systems.items():
        passed = sum(r["outcome"] == "PASSED" for r in group)
        status = system_status(group)
        place(label, group[0]["platform"], f"{SYSTEM_ICON[status]} {status} ({passed}/{len(group)})")
        print(f"::{SYSTEM_LEVEL[status]} title={label}::{status} — {passed}/{len(group)} playbooks passed")
    for b in missing:  # its job never uploaded results: never silently absent
        label = b.get("label") or b["batch_id"]
        count = len(b["playbooks"]) + len(b.get("covered") or {})
        place(label, b["platform"], f"{SYSTEM_ICON['NO RESULTS']} NO RESULTS (0/{count})")
        print(f"::error title={label}::NO RESULTS — the batch job uploaded no results "
              f"for its {count} playbooks")
    lines = ["## Results by device", "",
             "| Device | " + " | ".join(p.capitalize() for p in platforms) + " |",
             "|---|" + "---|" * len(platforms)]
    for device in sorted(grid):
        lines.append(f"| {device} | " + " | ".join(grid[device].get(p, "—") for p in platforms) + " |")
    text = "\n".join(lines) + "\n\n" + (by_configuration(rows) if rows else "_No batch results._\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)
    print(text)
    return 0


def main():
    if sys.argv[1:2] == ["--merge"]:
        return merge(sys.argv[2])
    if sys.argv[1:2] == ["--exit-code"]:  # the batch job's result, from the final batch.json
        failed = batch_failed(json.loads(Path(sys.argv[2]).read_text()), json.loads(os.environ["BATCH_JSON"]))
        if failed:
            print(f"::error::did not pass: {', '.join(failed)}")
        return 1 if failed else 0
    if sys.argv[1:2] == ["--retryable"]:  # playbooks to retry, one per line
        rows = json.loads(Path(sys.argv[2]).read_text())
        print("\n".join(r["playbook"] for r in rows if retryable(r)))
        return 0
    batch = json.loads(os.environ["BATCH_JSON"])
    out_dir = Path("test-results")
    out_dir.mkdir(exist_ok=True)
    first = {}
    if os.environ.get("RETRY_OF"):
        first = {r["playbook"]: r for r in json.loads(Path(os.environ["RETRY_OF"]).read_text())}
    judged, portal_url = judge(batch)
    rows = []
    for key, verdict in judged.items():
        row, prev = make_row(key, batch, verdict, portal_url), first.get(key)
        if prev and (verdict.outcome == REPORTING_ERROR or not retryable(prev)):
            # A retry nobody can read says nothing: the first attempt's result
            # stands, and one that is a result is never replaced.
            rows.append({**prev, "reason": f"{prev.get('reason') or prev['outcome']}; its retry gave no "
                                           f"readable result ({verdict.reason})"}
                        if verdict.outcome == REPORTING_ERROR else prev)
            continue
        if prev:
            if (out_dir / key).is_dir():  # keep the first attempt's files
                shutil.rmtree(out_dir / f"{key}-attempt1", ignore_errors=True)
                (out_dir / key).rename(out_dir / f"{key}-attempt1")
            row.update(attempt=prev.get("attempt", 1) + 1, first_outcome=prev["outcome"],
                       first_reason=prev.get("reason", ""),
                       batch_run_url=prev.get("batch_run_url") or prev.get("run_url", ""))
        write_summary(key, batch, verdict, out_dir)
        recording = os.environ.get("STACK_MODE") == "record"
        if os.environ.get("STACK_MODE") == "suite":
            import stack_suite
            recording = stack_suite.shared(batch["arch"], key)
        if recording and verdict.outcome in ("PASSED", "FAILED"):
            import stack_evidence
            try:
                row["stack_verified"] = stack_evidence.save(out_dir / key, key, batch, verdict)
            except Exception as exc:  # noqa: BLE001
                # Logs are private. Never include raw parser errors in public results.
                print(f"::warning::No usable stack evidence for {key} ({type(exc).__name__})")
                row["stack_verified"] = False
            if verdict.outcome == "PASSED" and not row["stack_verified"]:
                verdict = verdicts.Verdict(REPORTING_ERROR, "stack_evidence",
                                           "Missing or mismatched stack evidence")
                row.update(outcome=verdict.outcome, rc=2, cause=verdict.cause, reason=verdict.reason)
                (out_dir / key / "summary.json").write_text(
                    json.dumps(verdicts.make_summary(key, batch["platform"], verdict), indent=2),
                    encoding="utf-8")
        rows.append(row)
    retried = rows
    if first:
        rows = [next((n for n in retried if n["playbook"] == pb), old) for pb, old in first.items()]
    rows = with_covered(rows, batch)
    (out_dir / "batch.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            title = batch.get("label") or batch["batch_id"]
            title += f" — retry of {len(retried)} that did not run" if first else f" ({len(rows)} playbooks)"
            shown = retried if first else rows
            f.write(f"### {title}\n\n{table(shown, os.environ.get('RUN_URL', ''))}\n\n")
    for r in retried:
        print(f"{r['outcome']:<16}{r['playbook']}{retry_note(r)}")
        if r["outcome"] != "PASSED":
            kind = "error" if r["required"] else "warning"
            print(f"::{kind}::{r['playbook']} ({batch['batch_id']}): {r['outcome']}"
                  + (f" — {r['reason']}" if r["reason"] else ""))
    if os.environ.get("DEFER_EXIT"):
        return 0
    return 1 if batch_failed(rows, batch) else 0


if __name__ == "__main__":
    sys.exit(main())
