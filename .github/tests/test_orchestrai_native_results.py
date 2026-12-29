#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
"""
End-to-end tests of a batch job's reporting and retry decision against a
stand-in CI API: from GET /runs/{id} and /runs/{id}/tests to batch.json, the
job's exit code, and the workflow's own "Pick playbooks to retry" script.

The first class replays the nightlies of 2026-12-27 and 2026-12-28. The CI API
had stopped returning the address of the build behind a run, which the workflow
took for "no build, so nothing ran": both nights reported 398 of 398 checks as
NOT_RUN and ran nearly every batch a second time.

Usage:
    python3 .github/tests/test_orchestrai_native_results.py
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from fake_ci_api import RUN_ID, SCRIPTS, CiApi, http_error, result, results, run_view
import orchestrai_batch_verdict as bv  # noqa: E402 (fake_ci_api puts the scripts on the path)
import orchestrai_report as report  # noqa: E402
import create_failure_issues as issues  # noqa: E402

HERE = Path(__file__).resolve().parent
NIGHTLIES = json.loads((HERE / "fixtures" / "orchestrai_nightlies.json").read_text(encoding="utf-8"))
TWENTY = [f"book-{n:02d}" for n in range(20)]


def batch_of(playbooks, required=None, covered=None, **fields):
    return {"batch_id": "linux/halo", "label": "Halo · Linux", "platform": "linux", "arch": "halo",
            "playbooks": list(playbooks), "covered": covered or {},
            "required": list(playbooks if required is None else required), **fields}


class BatchJob(unittest.TestCase):
    """The batch job's steps, in a directory of their own."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def step(self, argv=(), api=None, **env):
        cwd = os.getcwd()
        os.chdir(self.dir)
        api = api or CiApi([run_view("passed")], [[]])
        try:
            with api.installed(GITHUB_STEP_SUMMARY=str(self.dir / "summary.md"), **env), \
                    mock.patch.object(sys, "argv", ["v", *argv]), \
                    contextlib.redirect_stdout(io.StringIO()) as self.log, \
                    contextlib.redirect_stderr(io.StringIO()):
                return bv.main()
        finally:
            os.chdir(cwd)

    def resolve(self, batch, api, run_id=RUN_ID, **env):
        """The "Resolve every playbook's verdict" step: {key: row}."""
        self.assertEqual(self.step(api=api, BATCH_JSON=json.dumps(batch), RUN_ID=run_id, DEFER_EXIT="1",
                                   RUN_URL="https://portal.example/run", **env), 0)
        self.rows = json.loads((self.dir / "test-results/batch.json").read_text(encoding="utf-8"))
        return {r["playbook"]: r for r in self.rows}

    def job_fails(self, batch):
        """The "Batch result" step."""
        return bool(self.step(["--exit-code", "test-results/batch.json"], BATCH_JSON=json.dumps(batch)))

    def retryable(self):
        self.step(["--retryable", "test-results/batch.json"])
        return self.log.getvalue().split()

    def outcomes(self):
        return Counter(r["outcome"] for r in self.rows)


class Nightlies(BatchJob):
    def night(self, date):
        """Every batch of a night: (rows, batches whose job fails, playbooks to retry)."""
        rows, failing, retries = [], [], []
        for batch in NIGHTLIES["batches"]:
            bad = NIGHTLIES["not_passed"][date].get(batch["batch_id"], {})
            tests = results({key: bad.get(key, "passed") for key in batch["playbooks"]})
            run = run_view("unstable" if bad else "passed", tests)
            self.assertNotIn("pipeline_url", run)
            self.resolve(batch, CiApi([run], [tests]))
            rows += self.rows
            failing += [batch["batch_id"]] if self.job_fails(batch) else []
            retries += self.retryable()
            shutil.rmtree(self.dir / "test-results")
        return rows, failing, retries

    def test_both_nights_report_what_ran_and_retry_nothing(self):
        for date, passed, failed in (("2026-12-27", 388, 10), ("2026-12-28", 374, 24)):
            rows, failing, retries = self.night(date)
            self.assertEqual(Counter(r["outcome"] for r in rows), {"PASSED": passed, "FAILED": failed}, date)
            self.assertEqual(retries, [], date)
            # Each batch with a failure is red; the gate fails only for those
            # that require something (the workflow's continue-on-error).
            self.assertEqual(set(failing), set(NIGHTLIES["not_passed"][date]), date)
            optional = {b["batch_id"] for b in NIGHTLIES["batches"] if not b["required"]}
            self.assertEqual(set(failing) & optional, {"linux/grgh", "windows/grgh"}, date)
            for r in rows:
                self.assertIn("&exec=", r["test_url"])

    def test_the_failures_are_the_playbooks_that_failed(self):
        rows, _, _ = self.night("2026-12-28")
        failed = {(r["batch_id"], r["playbook"]) for r in rows if r["outcome"] == "FAILED" and not r.get("covered_by")}
        self.assertEqual(failed, {(b, k) for b, keys in NIGHTLIES["not_passed"]["2026-12-28"].items() for k in keys})


class Reporting(BatchJob):
    def test_twenty_playbooks_nineteen_passes_one_failure(self):
        tests = results({k: "failed" if k == TWENTY[3] else "passed" for k in TWENTY})
        self.resolve(batch_of(TWENTY), CiApi([run_view("unstable", tests)], [tests]))
        self.assertEqual(self.outcomes(), {"PASSED": 19, "FAILED": 1})
        self.assertEqual(self.retryable(), [])
        self.assertTrue(self.job_fails(batch_of(TWENTY)))

    def test_a_passing_batch_passes_and_is_not_retried(self):
        tests = results(dict.fromkeys(TWENTY, "passed"))
        api = CiApi([run_view("passed", tests)], [tests])
        self.resolve(batch_of(TWENTY), api)
        self.assertEqual(self.outcomes(), {"PASSED": 20})
        self.assertEqual((self.retryable(), self.job_fails(batch_of(TWENTY))), ([], False))
        self.assertEqual(api.reads, {"run": 1, "tests": 1})  # once for the batch, not per playbook
        self.assertIn("### Halo · Linux (20 playbooks)", (self.dir / "summary.md").read_text(encoding="utf-8"))

    def test_an_api_failure_is_one_clear_error_not_twenty_not_runs(self):
        for answer in (http_error(403, "insufficient_scope", "needs results:read"), http_error(429, "rate_limited"),
                       http_error(500), TimeoutError("timed out")):
            self.resolve(batch_of(TWENTY), CiApi([run_view("passed", results(dict.fromkeys(TWENTY, "passed")))], [answer]))
            self.assertEqual(self.outcomes(), {"REPORTING_ERROR": 20}, answer)
            self.assertEqual(self.retryable(), [], answer)           # never runs hardware again
            self.assertTrue(self.job_fails(batch_of(TWENTY)), answer)  # and never passes the gate
            (reason,) = {r["reason"] for r in self.rows}
            self.assertIn("could not be read", reason)

    def test_a_crash_of_the_verdict_step_reports_every_playbook(self):
        with mock.patch.object(bv.verdicts, "read_evidence", side_effect=RuntimeError("boom")):
            self.resolve(batch_of(["a", "zh-CN/a"]), None)
        self.assertEqual({(r["outcome"], r["cause"]) for r in self.rows}, {("REPORTING_ERROR", "verdict_error")})
        self.assertEqual(self.retryable(), [])
        self.assertTrue((self.dir / "test-results/zh-CN/a/summary.json").is_file())

    def test_required_and_optional_failures(self):
        tests = results({"good": "passed", "bad": "failed"})
        # With nothing required the job is red, and continue-on-error in the workflow.
        for required, fails in ((["good"], False), (["bad"], True), (["good", "bad"], True), ([], True)):
            batch = batch_of(["good", "bad"], required=required)
            self.resolve(batch, CiApi([run_view("unstable", tests)], [tests]))
            self.assertEqual(self.job_fails(batch), fails, required)

    def test_an_unreadable_required_result_fails_and_an_optional_one_does_not(self):
        tests = [result("read"), result("unread", group=None)]
        for required, fails in ((["read"], False), (["unread"], True)):
            batch = batch_of(["read", "unread"], required=required)
            self.resolve(batch, CiApi([run_view("passed", tests)], [tests]))
            self.assertEqual(self.job_fails(batch), fails, required)

    def test_localized_results_are_their_own_and_covered_ones_are_the_english(self):
        batch = batch_of(["demo", "zh-CN/changed"], covered={"zh-CN/demo": "demo"}, required=["zh-CN/demo"])
        tests = results({"demo": "failed", "zh-CN/changed": "passed"})  # nothing ran for zh-CN/demo
        rows = self.resolve(batch, CiApi([run_view("unstable", tests)], [tests]))
        self.assertEqual({k: r["outcome"] for k, r in rows.items()},
                         {"demo": "FAILED", "zh-CN/changed": "PASSED", "zh-CN/demo": "FAILED"})
        self.assertEqual((rows["zh-CN/demo"]["covered_by"], rows["zh-CN/demo"]["test_url"]),
                         ("demo", rows["demo"]["test_url"]))
        self.assertTrue(self.job_fails(batch))

    def test_a_flaky_pass_is_a_pass_and_says_so(self):
        tests = [result("a", attempt=2, retry_of="sess-1-job-0", flaky=True)]
        rows = self.resolve(batch_of(["a"]), CiApi([run_view("passed", tests)], [tests]))
        self.assertEqual((rows["a"]["outcome"], rows["a"]["flaky"], rows["a"]["attempt"]), ("PASSED", True, 1))
        self.assertIn("flaky", bv.table(self.rows))

    def test_the_reports_keep_a_reporting_error_apart(self):
        tests = [result("a"), result("b", "failed"), result("c", group=None)]
        self.resolve(batch_of("abc"), CiApi([run_view("unstable", tests)], [tests]))
        body = report.render(report.collect(str(self.dir)))
        self.assertIn("❌ 1 failed, ❔ 1 not read (reporting error), ✅ 1 passed", body)
        self.assertIn("1 playbook: result not read** — reporting error:", body)
        self.assertNotIn("did not run", body)
        self.assertEqual([r["playbook"] for r in issues.failed_rows(self.dir)], ["b"])  # opens no issue for c


class Retry(BatchJob):
    BATCH = batch_of(["done", "broken", "lost", "zh-CN/lost2"], covered={"zh-CN/lost": "lost"})

    def first(self):
        tests = results({"done": "passed", "broken": "failed", "lost": "not_run", "zh-CN/lost2": "not_run"})
        self.resolve(self.BATCH, CiApi([run_view("failed", tests)], [tests]))
        shutil.copy(self.dir / "test-results/batch.json", self.dir / "attempt1.json")

    def retry(self, api, playbooks=("lost", "zh-CN/lost2"), **env):
        return self.resolve(dict(self.BATCH, playbooks=list(playbooks)), api, RETRY_OF="attempt1.json", **env)

    def test_only_the_playbooks_that_never_executed_are_retried(self):
        self.first()
        self.assertEqual(self.retryable(), ["lost", "zh-CN/lost2"])

    def test_a_batch_that_got_no_machine_is_retried_whole(self):
        self.resolve(self.BATCH, CiApi([run_view("error")], [[]]))
        self.assertEqual(self.outcomes(), {"NOT_RUN": 5})
        self.assertEqual(self.retryable(), self.BATCH["playbooks"])  # the covered one through its English

    def test_a_retry_needs_no_build_address_and_leaves_the_rest_alone(self):
        self.first()
        tests = results({"lost": "passed", "zh-CN/lost2": "failed"})
        rows = self.retry(CiApi([run_view("unstable", tests)], [tests]))
        self.assertEqual({k: (r["outcome"], r["attempt"]) for k, r in rows.items()},
                         {"done": ("PASSED", 1), "broken": ("FAILED", 1), "lost": ("PASSED", 2),
                          "zh-CN/lost2": ("FAILED", 2), "zh-CN/lost": ("PASSED", 2)})
        self.assertEqual(rows["lost"]["first_outcome"], "NOT_RUN")
        kept = {str(p.parent.relative_to(self.dir / "test-results").as_posix())
                for p in (self.dir / "test-results").rglob("summary.json")}
        self.assertEqual(kept, {"done", "broken", "lost", "lost-attempt1", "zh-CN/lost2", "zh-CN/lost2-attempt1"})

    def test_a_retry_that_cannot_be_read_replaces_nothing(self):
        self.first()
        before = {r["playbook"]: r["outcome"] for r in self.rows}
        rows = self.retry(CiApi([run_view("passed")], [http_error(500)]))
        self.assertEqual({k: r["outcome"] for k, r in rows.items()}, before)
        self.assertEqual(rows["lost"]["attempt"], 1)
        self.assertIn("its retry gave no readable result", rows["lost"]["reason"])
        self.assertTrue((self.dir / "test-results/lost/summary.json").is_file())
        self.assertFalse((self.dir / "test-results/lost-attempt1").exists())

    def test_a_result_is_never_replaced_even_if_it_is_run_again(self):
        self.first()
        tests = results({"done": "failed", "broken": "passed", "lost": "passed"})
        rows = self.retry(CiApi([run_view("unstable", tests)], [tests]), playbooks=["done", "broken", "lost"])
        self.assertEqual({k: rows[k]["outcome"] for k in ("done", "broken", "lost")},
                         {"done": "PASSED", "broken": "FAILED", "lost": "PASSED"})


@unittest.skipUnless(shutil.which("bash") and os.name == "posix", "runs the workflow's bash step")
class PickStep(BatchJob):
    """The workflow's "Pick playbooks to retry" script itself, with the real
    scripts and a fixed answer to GET /runs/{id}."""

    BATCH = batch_of(["done", "lost"])

    def setUp(self):
        super().setUp()
        import yaml
        workflow = yaml.safe_load((HERE.parent / "workflows/test-playbooks-orchestrai.yml").read_text(encoding="utf-8"))
        self.pick = next(s for s in workflow["jobs"]["test-batches"]["steps"] if s.get("id") == "pick")
        scripts = self.dir / ".github/scripts"
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        path = scripts / "orchestrai_trigger.py"
        main = 'if __name__ == "__main__":'
        source = path.read_text(encoding="utf-8")
        self.assertEqual(source.count(main), 1)
        path.write_text(source.replace(main, "def api(*args, **kwargs):\n"
                                             "    status = os.environ['FAKE_STATUS']\n"
                                             "    if not status:\n"
                                             "        raise ValueError('HTTP 503')\n"
                                             "    return {'run': {'status': status}}\n\n\n" + main), encoding="utf-8")

    def picks(self, status, wait="success", run_id=RUN_ID, unconfirmed="false", elapsed=0):
        """The playbooks the step hands to the retry, [] when it skips it."""
        output = self.dir / "output"
        output.write_text("")
        import time
        env = {**os.environ, "BATCHES": json.dumps({"linux/halo": self.BATCH}), "BATCH_ID": "linux/halo",
               "FIRST_WAIT": wait, "FIRST_UNCONFIRMED": unconfirmed, "RUN_ID": run_id, "FAKE_STATUS": status,
               "RETRY_START_LIMIT_MINUTES": str(self.pick["env"]["RETRY_START_LIMIT_MINUTES"]),
               "JOB_START": str(int(time.time()) - elapsed * 60), "RUN_STATUS_WAIT_SECONDS": "0",
               "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(self.dir / "summary.md"),
               "ORCHESTRAI_V2_CI_API_URL": "https://cp.example", "ORCHESTRAI_V2_OIDC_AUDIENCE": "https://p",
               "ORCHESTRAI_V2_PORTAL_URL": "https://p", "ORCHESTRAI_V2_WORKSPACE": "ws"}
        self.assertEqual(set(self.pick["env"]) - set(env), set())  # nothing the step reads is missing here
        done = subprocess.run(["bash", "-e", "-c", self.pick["run"]], cwd=self.dir, env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.said = done.stdout
        lines = dict(line.split("=", 1) for line in output.read_text().splitlines())
        return json.loads(lines.get("playbooks", "[]"))

    def not_run_batch(self):
        tests = results({"done": "passed", "lost": "not_run"})
        self.resolve(self.BATCH, CiApi([run_view("failed", tests)], [tests]))

    def test_a_playbook_that_never_executed_is_picked_alone(self):
        self.not_run_batch()
        for status in ("failed", "error", "unstable"):
            self.assertEqual(self.picks(status), ["lost"], status)

    def test_nothing_is_picked_after_a_pass_a_failure_or_a_reporting_error(self):
        passed, unstable = results({"done": "passed", "lost": "passed"}), results({"done": "passed", "lost": "failed"})
        for status, tests, answer in (("passed", passed, passed), ("unstable", unstable, unstable),
                                      ("passed", passed, http_error(500)), ("passed", passed, http_error(403)),
                                      ("passed", passed, []), ("unstable", unstable, []),
                                      ("passed", passed, [dict(t, group=None) for t in passed])):
            self.resolve(self.BATCH, CiApi([run_view(status, tests)], [answer]))
            self.assertEqual(self.picks(status), [], (status, answer))
            self.assertIn("Nothing to retry", self.said)

    def test_never_while_the_first_run_may_be_active(self):
        self.not_run_batch()
        for kwargs, why in ((dict(status="running"), "still running"), (dict(status="queued"), "still queued"),
                            (dict(status=""), "could not be read"), (dict(status="cancelled"), "was cancelled"),
                            (dict(status="failed", wait="failure"), "not seen to end"),
                            (dict(status="failed", unconfirmed="true"), "no definite answer"),
                            (dict(status="failed", elapsed=481), "min have passed")):
            self.assertEqual(self.picks(**kwargs), [], kwargs)
            self.assertIn(why, self.said)

    def test_a_refused_start_is_retried_and_an_unconfirmed_one_is_not(self):
        self.resolve(self.BATCH, None, run_id="")
        self.assertEqual(self.picks("", wait="failure", run_id=""), ["done", "lost"])
        self.resolve(self.BATCH, None, run_id="", START_UNCONFIRMED="true")
        self.assertEqual(self.outcomes(), {"REPORTING_ERROR": 2})
        self.assertEqual(self.picks("", wait="failure", run_id="", unconfirmed="true"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
