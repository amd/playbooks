#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
"""
Tests for one job per batch: the batch matrix and orchestrai_batch_verdict.py.

The verdicts are replaced by a stub that passes, fails or reports NOT_RUN by
playbook name; test_orchestrai_native_results.py runs the real ones.

Usage:
    python3 .github/tests/test_orchestrai_batch_verdict.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import orchestrai_batch_verdict as bv  # noqa: E402
from orchestrai_prepare_matrices import batch_matrix  # noqa: E402
from orchestrai_verdict import Verdict  # noqa: E402

def stub(*passing):
    """bv.judge by playbook name: good-*, bad-*, norun-*; those in passing pass."""
    verdicts = {"good": Verdict("PASSED"), "bad": Verdict("FAILED"),
                "norun": Verdict("NOT_RUN", "never_ran", "machine never came back"),
                "unread": Verdict("REPORTING_ERROR", "results_unavailable", "HTTP 500")}
    return lambda batch: ({pb: verdicts["good" if pb in passing else pb.split("-")[0]]
                           for pb in batch["playbooks"]}, "https://portal.example")


class BatchMatrix(unittest.TestCase):
    def test_one_entry_per_batch_with_its_playbooks_and_required_ones(self):
        matrix = [
            {"playbook": "a", "platform": "linux", "arch": "halo", "batch_id": "linux/halo", "required": True},
            {"playbook": "b", "platform": "linux", "arch": "halo", "batch_id": "linux/halo", "required": False},
            {"playbook": "a", "platform": "windows", "arch": "grgh", "batch_id": "windows/grgh", "required": False},
        ]
        self.assertEqual(batch_matrix(matrix, {"halo": "Halo", "grgh": "Gorgon Halo"}), [
            {"batch_id": "linux/halo", "platform": "linux", "arch": "halo", "locale": "",
             "label": "Halo · Linux", "playbooks": ["a", "b"], "required": ["a"], "count": 2},
            {"batch_id": "windows/grgh", "platform": "windows", "arch": "grgh", "locale": "",
             "label": "Gorgon Halo · Windows", "playbooks": ["a"], "required": [], "count": 1},
        ])

    def test_localized_batches_are_batches_too(self):
        matrix = [{"playbook": "a", "platform": "linux", "arch": "halo", "required": False,
                   "batch_id": "linux/halo", "locale": "zh-CN", "key": "zh-CN/a"}]
        self.assertEqual([(b["label"], b["locale"]) for b in batch_matrix(matrix, {"halo": "Halo"})],
                         [("Halo · Linux [zh-CN]", "zh-CN")])

    def test_two_batches_of_one_device_and_os_are_told_apart(self):
        matrix = [{"playbook": "a", "platform": "linux", "arch": "halo", "batch_id": "linux/halo"},
                  {"playbook": "b", "platform": "linux", "arch": "halo", "batch_id": "linux/halo+ram_128gb"}]
        self.assertEqual([b["label"] for b in batch_matrix(matrix, {"halo": "Halo"})],
                         ["Halo · Linux", "Halo · Linux (ram_128gb)"])

    def test_the_config_names_every_device_it_tags(self):
        import yaml
        cfg = yaml.safe_load((HERE.parent / "orchestrai-config.yml").read_text())
        self.assertLessEqual(set(cfg["device_to_gfx"]) - {"grgh_box", "mdsh", "grgp", "mdsp"},
                             set(cfg["device_names"]))


class BatchVerdict(unittest.TestCase):
    def run_batch(self, playbooks, required):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        summary = Path(tmp.name, "summary.md")
        batch = {"batch_id": "linux/halo", "platform": "linux", "arch": "halo",
                 "playbooks": playbooks, "required": required}
        cwd = os.getcwd()
        os.chdir(tmp.name)
        try:
            with mock.patch.object(bv, "judge", stub()), \
                    mock.patch.dict(os.environ, {"BATCH_JSON": json.dumps(batch),
                                                 "GITHUB_STEP_SUMMARY": str(summary)}), \
                    mock.patch("sys.stdout"):
                rc = bv.main()
            rows = json.loads(Path("test-results/batch.json").read_text())
            kept = sorted(p.name for p in Path("test-results").iterdir() if p.is_dir())
        finally:
            os.chdir(cwd)
        return rc, rows, kept, summary.read_text(encoding="utf-8")

    def test_every_playbook_is_resolved_and_kept_apart(self):
        rc, rows, kept, summary = self.run_batch(["good-a", "bad-b", "norun-c"], ["good-a"])
        self.assertEqual([(r["playbook"], r["outcome"]) for r in rows],
                         [("good-a", "PASSED"), ("bad-b", "FAILED"), ("norun-c", "NOT_RUN")])
        self.assertEqual(kept, ["bad-b", "good-a", "norun-c"])
        self.assertEqual([r["rc"] for r in rows], [0, 1, 2])
        self.assertIn("machine never came back", summary)
        self.assertIn("### linux/halo (3 playbooks)", summary)

    def test_only_a_required_failure_fails_the_batch(self):
        self.assertEqual(self.run_batch(["good-a", "bad-b"], ["good-a"])[0], 0)
        self.assertEqual(self.run_batch(["good-a", "bad-b"], ["bad-b"])[0], 1)
        self.assertEqual(self.run_batch(["norun-c"], ["norun-c"])[0], 1)
        self.assertEqual(self.run_batch(["unread-d"], ["unread-d"])[0], 1)  # unknown is not a pass
        self.assertEqual(self.run_batch(["good-a", "unread-d"], ["good-a"])[0], 0)

    def test_a_batch_with_nothing_required_still_shows_its_failures(self):
        # continue-on-error in the workflow keeps it from failing the run.
        self.assertEqual(self.run_batch(["good-a", "bad-b"], [])[0], 1)
        self.assertEqual(self.run_batch(["good-a"], [])[0], 0)

    def test_only_playbooks_that_provably_never_ran_are_retried(self):
        rows = [{"playbook": p, "outcome": o, "cause": c} for p, o, c in (
            ("good-a", "PASSED", ""), ("bad-b", "FAILED", ""),
            ("norun-c", "NOT_RUN", "never_ran"), ("nostart-e", "NOT_RUN", "never_started"),
            ("hang-d", "INTERRUPTED", "did_not_finish"),          # a hang or a lost machine
            ("unread-f", "REPORTING_ERROR", "results_unavailable"),  # unknown is not "never ran"
            ("odd-g", "REPORTING_ERROR", "never_ran"), ("cancelled-i", "NOT_RUN", "run_cancelled"),
            ("nobuild-j", "NOT_RUN", "no_build"), ("old-h", "NOT_RUN", ""))]  # no cause: older verdict
        with tempfile.TemporaryDirectory() as d:
            Path(d, "batch.json").write_text(json.dumps(rows))
            out = subprocess.run([sys.executable, str(HERE.parent / "scripts/orchestrai_batch_verdict.py"),
                                  "--retryable", str(Path(d, "batch.json"))], capture_output=True, text=True)
        self.assertEqual(out.stdout.split(), ["norun-c", "nostart-e"])

    def test_errors_show_as_failures_and_infrastructure_as_not_run(self):
        row = lambda o: {"outcome": o}  # noqa: E731
        self.assertEqual(bv.system_status([row("PASSED"), row("ERROR")]), "FAIL")
        self.assertEqual(bv.system_status([row("PASSED"), row("SOMETHING_NEW")]), "FAIL")
        self.assertEqual(bv.system_status([row("PASSED"), row("INTERRUPTED"), row("NOT_RUN")]), "NOT RUN")
        self.assertEqual(bv.system_status([row("PASSED"), row("REPORTING_ERROR"), row("NOT_RUN")]), "REPORTING ERROR")
        self.assertEqual(bv.system_status([row("FAILED"), row("REPORTING_ERROR")]), "FAIL")

    def test_a_batch_without_results_is_reported_not_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a").mkdir()
            Path(d, "a", "batch.json").write_text(json.dumps([
                {"playbook": "x", "batch_id": "linux/halo", "label": "Halo · Linux", "platform": "linux",
                 "outcome": "PASSED", "required": True, "rp_url": "", "reason": ""}]))
            expected = [{"batch_id": "linux/halo", "label": "Halo · Linux", "platform": "linux", "playbooks": ["x"]},
                        {"batch_id": "windows/stx", "label": "Strix · Windows", "platform": "windows",
                         "playbooks": ["x", "y"]}]
            out = subprocess.run([sys.executable, str(HERE.parent / "scripts/orchestrai_batch_verdict.py"),
                                  "--merge", d], capture_output=True, text=True,
                                 env={**os.environ, "EXPECTED_BATCHES": json.dumps(expected),
                                      "GITHUB_STEP_SUMMARY": ""})
        self.assertIn("| Strix | — | ⚠️ NO RESULTS (0/2) |", out.stdout)
        self.assertIn("::error title=Strix · Windows::NO RESULTS", out.stdout)

    def test_a_retry_replaces_the_first_attempt_and_the_job_judges_both(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        batch = {"batch_id": "linux/halo", "label": "Halo · Linux", "platform": "linux", "arch": "halo",
                 "playbooks": ["good-a", "norun-c"], "required": ["good-a", "norun-c"]}
        cwd = os.getcwd()
        os.chdir(tmp.name)
        try:
            with mock.patch.object(bv, "judge", stub()), mock.patch("sys.stdout"), \
                    mock.patch.dict(os.environ, {"BATCH_JSON": json.dumps(batch), "DEFER_EXIT": "1",
                                                 "GITHUB_STEP_SUMMARY": ""}):
                self.assertEqual(bv.main(), 0)  # deferred, though norun-c did not run
            Path("first.json").write_text(Path("test-results/batch.json").read_text())
            # The retry: norun-c now passes.
            retry = dict(batch, playbooks=["norun-c"])
            with mock.patch.object(bv, "judge", stub("norun-c")), mock.patch("sys.stdout"), \
                    mock.patch.dict(os.environ, {"BATCH_JSON": json.dumps(retry), "RETRY_OF": "first.json",
                                                 "DEFER_EXIT": "1", "GITHUB_STEP_SUMMARY": ""}):
                bv.main()
            rows = {r["playbook"]: r for r in json.loads(Path("test-results/batch.json").read_text())}
            kept = sorted(p.name for p in Path("test-results").iterdir() if p.is_dir())
            with mock.patch.dict(os.environ, {"BATCH_JSON": json.dumps(batch)}), \
                    mock.patch.object(sys, "argv", ["v", "--exit-code", "test-results/batch.json"]), \
                    mock.patch("sys.stdout"):
                final = bv.main()
        finally:
            os.chdir(cwd)
        self.assertEqual((rows["norun-c"]["outcome"], rows["norun-c"]["attempt"], rows["norun-c"]["first_outcome"]),
                         ("PASSED", 2, "NOT_RUN"))
        self.assertEqual((rows["good-a"]["outcome"], rows["good-a"]["attempt"]), ("PASSED", 1))
        self.assertEqual(kept, ["good-a", "norun-c", "norun-c-attempt1"])
        self.assertEqual(final, 0)  # passed on retry
        self.assertIn("(retry 1; first: NOT_RUN)", bv.by_configuration(list(rows.values())))

    def test_the_job_still_fails_when_the_retry_does_not_run_either(self):
        rows = [{"playbook": "norun-c", "required": True, "outcome": "NOT_RUN"}]
        self.assertEqual(bv.batch_failed(rows, {"required": ["norun-c"]}), ["norun-c"])

    def test_merge_reports_each_system_then_every_playbook(self):
        batches = {"Halo · Linux": ("linux", [("a", "PASSED"), ("b", "FAILED")]),
                   "Halo · Windows": ("windows", [("a", "PASSED"), ("b", "PASSED")]),
                   "Strix · Linux": ("linux", [("a", "NOT_RUN")])}
        with tempfile.TemporaryDirectory() as d:
            for i, (label, (platform, rows)) in enumerate(batches.items()):
                Path(d, f"batch-results-{i}").mkdir()
                Path(d, f"batch-results-{i}", "batch.json").write_text(json.dumps([
                    {"playbook": pb, "batch_id": f"{platform}/x", "label": label, "platform": platform,
                     "required": True, "outcome": outcome, "rp_url": "", "reason": ""} for pb, outcome in rows]))
            out = subprocess.run([sys.executable, str(HERE.parent / "scripts/orchestrai_batch_verdict.py"),
                                  "--merge", d], capture_output=True, text=True,
                                 env={**os.environ, "GITHUB_STEP_SUMMARY": ""})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("| Halo | ❌ FAIL (1/2) | ✅ PASS (2/2) |", out.stdout)
        self.assertIn("| Strix | ⚠️ NOT RUN (0/1) | — |", out.stdout)
        self.assertIn("::error title=Halo · Linux::FAIL", out.stdout)
        self.assertIn("::notice title=Halo · Windows::PASS", out.stdout)
        # The configuration table: playbooks x configurations, — where a playbook did not run.
        self.assertIn("## OrchestrAI playbooks by configuration", out.stdout)
        self.assertIn("| Playbook | Halo · Linux | Halo · Windows | Strix · Linux |", out.stdout)
        self.assertIn("| `b` | ❌ FAILED ✦ | ✅ PASSED ✦ | — |", out.stdout)

    def test_configuration_cells_link_the_job_reportportal_and_live_run(self):
        row = {"playbook": "a", "batch_id": "linux/halo", "label": "Halo · Linux", "platform": "linux",
               "required": False, "outcome": "PASSED", "rp_url": "https://rp/1", "reason": "",
               "job_url": "https://gh/job/9", "run_url": "https://oai/run/7"}
        table = bv.by_configuration([row])
        self.assertIn("| Playbook | Halo · Linux<br>[live results](https://oai/run/7) |", table)
        self.assertIn("| `a` | ✅ [PASSED](https://gh/job/9) · [ReportPortal](https://rp/1) |", table)
        table = bv.by_configuration([dict(row, rp_url="", test_url="https://oai/run/7?exec=1")])
        self.assertIn("| `a` | ✅ [PASSED](https://gh/job/9) · [test](https://oai/run/7?exec=1) |", table)

    def test_a_retried_row_keeps_the_batch_run_in_the_header(self):
        first = {"playbook": "a", "batch_id": "linux/halo", "label": "Halo · Linux", "platform": "linux",
                 "required": False, "outcome": "PASSED", "rp_url": "", "reason": "", "job_url": "",
                 "attempt": 2, "first_outcome": "NOT_RUN", "run_url": "https://oai/run/retry",
                 "batch_run_url": "https://oai/run/batch"}
        second = dict(first, playbook="b", attempt=1, run_url="https://oai/run/batch")
        table = bv.by_configuration([first, second])
        self.assertIn("Halo · Linux<br>[live results](https://oai/run/batch)", table)
        self.assertIn("[retry run](https://oai/run/retry)", table)


class Workflows(unittest.TestCase):
    """The workflow contracts the batch job and !orc rely on."""

    @staticmethod
    def load(name):
        import yaml
        return yaml.safe_load((HERE.parent / "workflows" / name).read_text())

    def test_no_wait_fails_the_batch_job_and_no_retry_runs_once_cancelled(self):
        job = self.load("test-playbooks-orchestrai.yml")["jobs"]["test-batches"]
        steps = {s.get("id"): s for s in job["steps"] if s.get("id")}
        for sid in ("wait", "retry_python", "retry_deps", "retry_trigger", "retry_wait", "retry_resolve"):
            self.assertIs(steps[sid].get("continue-on-error"), True, sid)
        retry = [s for s in job["steps"] if ("pick" in str(s.get("if", "")) or "retry" in str(s.get("if", ""))
                 or s.get("id") == "pick") and "--cancel" not in s.get("run", "")]
        self.assertGreaterEqual(len(retry), 6)
        for s in retry:
            self.assertTrue(s["if"].startswith("!cancelled()"), s.get("name") or s.get("uses"))
        self.assertLessEqual(job["timeout-minutes"], 1440)  # the GITHUB_TOKEN's lifetime
        # Each later stage needs the one before it to have produced something.
        self.assertIn("steps.retry_deps.outcome == 'success'", steps["retry_trigger"]["if"])
        self.assertIn("[matrix.batch_id]", steps["retry_wait"]["if"])
        # Only a retry run seen to end replaces the first attempt's results.
        self.assertIn("steps.retry_wait.outcome == 'success'", steps["retry_resolve"]["if"])

    def test_a_retry_waits_for_the_first_run_to_end(self):
        job = self.load("test-playbooks-orchestrai.yml")["jobs"]["test-batches"]
        pick = next(s for s in job["steps"] if s.get("id") == "pick")
        self.assertEqual(pick["env"]["FIRST_WAIT"], "${{ steps.wait.outcome }}")
        self.assertIn('[ "$FIRST_WAIT" != "success" ]', pick["run"])  # a gave-up wait proves nothing
        self.assertIn("--run-status", pick["run"])
        self.assertIn("never_started|passed|failed|unstable|error) ;;", pick["run"])  # not cancelled, not unknown
        # A start with no definite answer may have made a run: never retry it.
        self.assertIn("needs.detect-and-trigger.outputs.unconfirmed", pick["env"]["FIRST_UNCONFIRMED"])
        self.assertIn('[ "$FIRST_UNCONFIRMED" = "true" ]', pick["run"])

    def test_suite_defers_start_until_the_serial_job(self):
        jobs = self.load("test-playbooks-orchestrai.yml")["jobs"]
        setup = next(s for s in jobs["detect-and-trigger"]["steps"] if s.get("id") == "trigger")
        self.assertIn("inputs.stack_mode != 'suite'", setup["if"])
        job = jobs["test-batches"]
        self.assertIn("inputs.stack_mode == 'suite' && 1", job["strategy"]["max-parallel"])
        self.assertIs(job["strategy"]["fail-fast"], False)
        serial = next(s for s in job["steps"] if s.get("id") == "serial")
        self.assertEqual(serial["if"], "inputs.stack_mode == 'suite'")
        self.assertEqual(serial["env"]["MACHINES_PER_HW_GROUP"], "1")
        self.assertEqual(serial["env"]["ORCHESTRAI_PLAYBOOK_SHA"], "${{ github.sha }}")
        self.assertEqual(serial["env"]["STACK_BATCH_ID"], "${{ matrix.batch_id }}")
        pick = next(s for s in job["steps"] if s.get("id") == "pick")
        self.assertIn("inputs.stack_layout != 'shared'", pick["if"])

    def test_every_verdict_step_reads_its_own_run_by_id(self):
        for name, first in (("test-playbooks-orchestrai.yml", "detect-and-trigger"),
                            ("orchestrai-pr-command.yml", "command")):
            jobs = self.load(name)["jobs"]
            job = jobs["test-batches"]
            self.assertEqual(job["permissions"]["id-token"], "write", name)
            self.assertIn("steps.trigger.outputs.unconfirmed", jobs[first]["outputs"]["unconfirmed"], name)
            resolve = next(s for s in job["steps"] if s.get("run", "").endswith("orchestrai_batch_verdict.py")
                           and "RETRY_OF" not in s["run"])
            source = "needs.%s.outputs.run_ids" % first
            if first == "detect-and-trigger":
                source = "steps.serial.outputs.run_ids || " + source
                wait = next(s for s in job["steps"] if s.get("id") == "wait")
                self.assertEqual(wait["env"]["RUN_ID"], resolve["env"]["RUN_ID"])
                self.assertIn("steps.serial.outputs.unconfirmed", resolve["env"]["START_UNCONFIRMED"])
            self.assertEqual(resolve["env"]["RUN_ID"],
                             "${{ fromJson(%s || '{}')[matrix.batch_id] }}" % source)
            self.assertIn(f"needs.{first}.outputs.unconfirmed", resolve["env"]["START_UNCONFIRMED"])
        retry = next(s for s in self.load("test-playbooks-orchestrai.yml")["jobs"]["test-batches"]["steps"]
                     if s.get("id") == "retry_resolve")
        self.assertEqual(retry["env"]["RUN_ID"], "${{ fromJson(steps.retry_trigger.outputs.run_ids || '{}')[matrix.batch_id] }}")

    def test_a_cancelled_job_cancels_its_first_and_retry_runs(self):
        job = self.load("test-playbooks-orchestrai.yml")["jobs"]["test-batches"]
        cancels = [s for s in job["steps"] if "--cancel" in s.get("run", "")]
        step, retry = cancels
        self.assertEqual(step["if"], "cancelled() || (inputs.stack_mode == 'suite' && steps.wait.outcome != 'success')")
        self.assertIn("steps.serial.outputs.run_ids", step["env"]["RUN_IDS"])
        # Nothing before it keeps working once the job is cancelled.
        before = job["steps"][:job["steps"].index(step)]
        self.assertFalse([s.get("name") for s in before if "always()" in str(s.get("if", ""))])
        self.assertIn("needs.detect-and-trigger.outputs.run_ids", step["env"]["RUN_IDS"])
        self.assertIn("steps.retry_trigger.outputs.run_ids", step["env"]["RUN_IDS"])
        # A retry that was not seen to end (no machine in time, or the wait gave
        # up): nothing reads its results, so only its run is cancelled.
        self.assertEqual(retry["if"], "!cancelled() && fromJson(steps.retry_trigger.outputs.run_ids || '{}')"
                                      "[matrix.batch_id] && steps.retry_wait.outcome != 'success'")
        self.assertNotIn("needs.detect-and-trigger", retry["env"]["RUN_IDS"])
        self.assertIn("steps.retry_trigger.outputs.run_ids", retry["env"]["RUN_IDS"])

    def test_a_cancelled_run_cancels_every_run_detect_and_trigger_started(self):
        wf = self.load("test-playbooks-orchestrai.yml")
        self.assertIn("pull_request", wf["concurrency"]["cancel-in-progress"])  # why this is needed
        # Cancelled mid-trigger: Detect & Trigger's own last step.
        step = next(s for s in wf["jobs"]["detect-and-trigger"]["steps"] if "--cancel" in s.get("run", ""))
        # Or failed after starting runs: test-batches is then skipped and nothing reads them.
        self.assertTrue(step["if"].startswith("(cancelled() || failure())"))
        self.assertEqual(step["env"]["RUN_ID_MAP"], "${{ steps.trigger.outputs.run_ids }}")
        # Cancelled later, including batches whose Test job never got a runner.
        job = wf["jobs"]["cancel-runs"]
        self.assertEqual(job["needs"], ["detect-and-trigger", "test-batches"])
        self.assertTrue(job["if"].startswith("cancelled()"))
        self.assertEqual(job["permissions"]["id-token"], "write")
        step = next(s for s in job["steps"] if "--cancel" in s.get("run", ""))
        self.assertEqual(step["env"]["RUN_ID_MAP"], "${{ needs.detect-and-trigger.outputs.run_ids }}")

    def test_a_cancelled_orc_command_cancels_every_run_it_started(self):
        wf = self.load("orchestrai-pr-command.yml")
        self.assertIs(wf["concurrency"]["cancel-in-progress"], True)  # why this is needed
        # Cancelled while the command job runs: its own last step.
        step = next(s for s in wf["jobs"]["command"]["steps"] if "--cancel" in s.get("run", ""))
        # Or failed after starting runs: test-batches is then skipped and nothing reads them.
        self.assertTrue(step["if"].startswith("(cancelled() || failure())"))
        # It runs in the PR's checkout: isolated, so a json.py there is never imported.
        self.assertIn("python3 -I -c '", step["run"])
        self.assertEqual(step["env"]["RUN_ID_MAP"], "${{ steps.trigger.outputs.run_ids }}")
        # Cancelled later, including batches whose Test jobs never started.
        job = wf["jobs"]["cancel-runs"]
        self.assertEqual(job["needs"], ["command", "test-batches"])
        self.assertTrue(job["if"].startswith("cancelled()"))
        self.assertEqual(job["permissions"]["id-token"], "write")
        step = next(s for s in job["steps"] if "--cancel" in s.get("run", ""))
        self.assertEqual(step["env"]["RUN_ID_MAP"], "${{ needs.command.outputs.run_ids }}")
        # The run_ids map becomes the space-separated RUN_IDS --cancel reads.
        snippet = step["run"].split("python3 -c '", 1)[1].split("'", 1)[0]
        out = subprocess.run([sys.executable, "-c", snippet], capture_output=True, text=True, check=True,
                             env={**os.environ, "RUN_ID_MAP": json.dumps({"linux/halo": "r1", "windows/stx": "r2"})})
        self.assertEqual(out.stdout.split(), ["r1", "r2"])

    def test_results_by_device_knows_every_expected_batch(self):
        step = next(s for s in self.load("test-playbooks-orchestrai.yml")["jobs"]["playbook-results"]["steps"]
                    if "--merge" in s.get("run", ""))
        self.assertIn("outputs.batch_matrix", step["env"]["EXPECTED_BATCHES"])

    def test_only_an_authorized_command_shares_the_orc_concurrency_group(self):
        wf = self.load("orchestrai-pr-command.yml")
        condition = wf["jobs"]["command"]["if"]
        group = wf["concurrency"]["group"]
        self.assertIn(f"({condition}) && format('orchestrai-orc-", group)
        self.assertIn("|| format('orchestrai-orc-ignored-{0}', github.run_id)", group)

    def test_the_orc_comment_reports_every_batch(self):
        jobs = self.load("orchestrai-pr-command.yml")["jobs"]
        upload = next(s for s in jobs["test-batches"]["steps"] if "upload-artifact" in s.get("uses", ""))
        self.assertTrue(upload["with"]["name"].startswith("batch-results-"))
        report = jobs["report"]["steps"]
        download = next(s for s in report if "download-artifact" in s.get("uses", ""))
        self.assertEqual(download["with"]["pattern"], "batch-results-*")
        step = next(s for s in report if "orchestrai_report.py" in s.get("run", ""))
        self.assertIn("outputs.batch_matrix", step["env"]["EXPECTED_BATCHES"])

    def test_a_retry_tests_the_commit_the_first_attempt_resolved(self):
        jobs = self.load("test-playbooks-orchestrai.yml")["jobs"]
        self.assertIn("steps.trigger.outputs.playbook_sha", jobs["detect-and-trigger"]["outputs"]["playbook_sha"])
        env = next(s for s in jobs["test-batches"]["steps"] if s.get("id") == "retry_trigger")["env"]
        self.assertEqual(env["ORCHESTRAI_PLAYBOOK_SHA"], "${{ needs.detect-and-trigger.outputs.playbook_sha }}")
        self.assertEqual(env["ORCHESTRAI_PLAYBOOK_REPO"], "${{ needs.detect-and-trigger.outputs.playbook_repo }}")
        self.assertNotIn("ORCHESTRAI_PLAYBOOK_REF", env)

    def test_orc_runs_the_controller_from_its_own_revision(self):
        jobs = self.load("orchestrai-pr-command.yml")["jobs"]
        command = jobs["command"]["steps"]
        self.assertIn({"path": ".orc", "persist-credentials": False},
                      [s.get("with") for s in command if "checkout" in s.get("uses", "")])
        for s in command:
            if ".github/scripts/" in s.get("run", ""):
                self.assertIn(".orc/.github/scripts/", s["run"], s.get("name"))
        for name in ("test-batches", "report"):
            for s in jobs[name]["steps"]:
                if "checkout" in s.get("uses", ""):
                    self.assertNotIn("ref", s.get("with") or {}, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
