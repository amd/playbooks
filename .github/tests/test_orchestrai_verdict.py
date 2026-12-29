#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
"""
Tests for orchestrai_verdict.py: how a batch's results are read from the CI API
(late, partial, refused, unreachable) and how each playbook is judged from them.

Usage:
    python3 .github/tests/test_orchestrai_verdict.py
"""
import contextlib
import io
import unittest
from pathlib import Path

from fake_ci_api import RUN_ID, CiApi, http_error, result, results, run_view, trigger
import orchestrai_verdict as v  # noqa: E402 (fake_ci_api puts the scripts on the path)
from orchestrai_keys import group_id  # noqa: E402

TWENTY = [f"playbook-{n:02d}" for n in range(20)]


class Base(unittest.TestCase):
    def read(self, api, keys, **kwargs):
        with api.installed(), contextlib.redirect_stdout(io.StringIO()) as self.log:
            return v.read_evidence(trigger.control_plane(), RUN_ID, [group_id(k) for k in keys], **kwargs)

    def judge(self, api, keys, **kwargs):
        """{key: Verdict}, each checked for the rule that matters most: only a
        cause that proves the playbook never executed may be retried."""
        evidence = self.read(api, keys, **kwargs)
        out = {k: v.resolve(group_id(k), evidence) for k in keys}
        for verdict in out.values():
            if verdict.outcome == v.REPORTING_ERROR:
                self.assertNotIn(verdict.cause, v.RETRY_CAUSES)
                self.assertTrue(verdict.reason)
        return out

    def outcomes(self, api, keys, **kwargs):
        return {k: (r.outcome, r.cause) for k, r in self.judge(api, keys, **kwargs).items()}


class Results(Base):
    def test_nineteen_passes_and_one_failure_are_exactly_that(self):
        tests = results({k: "failed" if k == TWENTY[7] else "passed" for k in TWENTY})
        got = self.outcomes(CiApi([run_view("unstable", tests)], [tests]), TWENTY)
        self.assertEqual([k for k, o in got.items() if o == ("PASSED", "")], [k for k in TWENTY if k != TWENTY[7]])
        self.assertEqual(got[TWENTY[7]], ("FAILED", ""))

    def test_results_are_read_once_for_the_whole_batch(self):
        tests = results(dict.fromkeys(TWENTY, "passed"))
        api = CiApi([run_view("passed", tests)], [tests])
        self.judge(api, TWENTY)
        self.assertEqual(api.reads, {"run": 1, "tests": 1})

    def test_the_run_result_is_never_copied_onto_the_playbooks(self):
        # Unstable though every test passed (say, the results export failed).
        tests = results({"a": "passed", "b": "passed"})
        self.assertEqual(set(self.outcomes(CiApi([run_view("unstable", tests)], [tests]), ["a", "b"]).values()),
                         {("PASSED", "")})
        # And a passed run does not vouch for a playbook it has no result for.
        got = self.outcomes(CiApi([run_view("passed", tests)], [tests]), ["a", "b", "c"])
        self.assertEqual(got["c"], ("REPORTING_ERROR", "no_result"))
        self.assertEqual(got["a"], ("PASSED", ""))

    def test_an_error_or_a_timeout_of_the_test_is_a_failure(self):
        tests = results({"a": "error", "b": "timed_out"})
        self.assertEqual(self.outcomes(CiApi([run_view("unstable", tests)], [tests]), ["a", "b"]),
                         {"a": ("FAILED", ""), "b": ("FAILED", "")})

    def test_skipped_only_is_not_a_pass(self):
        tests = results({"a": "skipped"})
        self.assertEqual(self.outcomes(CiApi([run_view("passed", tests)], [tests]), ["a"]), {"a": ("NOT_RUN", "skipped")})
        self.assertNotIn("skipped", v.RETRY_CAUSES)

    def test_localized_and_english_results_are_told_apart(self):
        tests = results({"pytorch-finetuning": "failed", "zh-CN/pytorch-finetuning": "passed"})
        self.assertEqual({t["group"] for t in tests}, {"playbook-pytorch-finetuning", "playbook-zh-CN-pytorch-finetuning"})
        self.assertEqual(self.outcomes(CiApi([run_view("unstable", tests)], [tests]),
                                       ["pytorch-finetuning", "zh-CN/pytorch-finetuning"]),
                         {"pytorch-finetuning": ("FAILED", ""), "zh-CN/pytorch-finetuning": ("PASSED", "")})


class MissingEvidence(Base):
    """What says nothing about the playbook is a reporting error, not NOT_RUN."""

    def test_an_empty_answer_of_a_run_that_executed(self):
        for status, tests in (("passed", results({"a": "passed"})), ("unstable", results({"a": "failed"}))):
            got = self.outcomes(CiApi([run_view(status, tests)], [[]]), ["a"])
            self.assertEqual(got, {"a": ("REPORTING_ERROR", "no_result")}, status)
        # Also when the run's own counts are missing: it passed, so it executed.
        self.assertEqual(self.outcomes(CiApi([run_view("passed")], [[]]), ["a"]), {"a": ("REPORTING_ERROR", "no_result")})
        self.assertEqual(self.outcomes(CiApi([run_view("unstable")], [[]]), ["a"]), {"a": ("REPORTING_ERROR", "no_result")})

    def test_a_null_group_names_nobody_and_spares_the_named_ones(self):
        tests = [result("a"), result("b", group=None)]
        got = self.judge(CiApi([run_view("passed", tests)], [tests]), ["a", "b"])
        self.assertEqual(got["a"].outcome, "PASSED")
        self.assertEqual((got["b"].outcome, got["b"].cause), ("REPORTING_ERROR", "no_group"))
        self.assertIn("1 of the run's 2 results", got["b"].reason)

    def test_a_control_plane_without_the_group_field_is_not_waited_for(self):
        tests = results(dict.fromkeys(TWENTY, "passed"))
        for test in tests:
            del test["group"]
        api = CiApi([run_view("passed", tests)], [tests])
        self.assertEqual(set(self.outcomes(api, TWENTY).values()), {("REPORTING_ERROR", "no_group")})
        self.assertEqual(api.reads["tests"], 1)

    def test_api_failures(self):
        run = run_view("passed", results({"a": "passed"}))
        for answer in (http_error(403, "insufficient_scope", "needs results:read"), http_error(401, "token_inactive"),
                       http_error(404, "run_not_found"), http_error(429, "rate_limited"), http_error(500), http_error(502, "portal_error"),
                       TimeoutError("timed out"), OSError("unreachable"), (200, None), (200, {"tests": None})):
            api = CiApi([run], [answer])
            self.assertEqual(self.outcomes(api, ["a"]), {"a": ("REPORTING_ERROR", "results_unavailable")}, answer)
            self.assertLess(api.clock.now - 1000, v.RESULTS_WAIT_SECONDS + 3 * v.READ_RETRY_SECONDS, answer)
        # The run itself unreadable is no better.
        self.assertEqual(self.outcomes(CiApi([http_error(503)], [[]]), ["a"]), {"a": ("REPORTING_ERROR", "results_unavailable")})

    def test_the_reason_names_the_refusal(self):
        got = self.judge(CiApi([run_view("passed")], [http_error(403, "insufficient_scope", "needs results:read")]), ["a"])
        self.assertIn("HTTP 403 insufficient_scope", got["a"].reason)

    def test_an_outage_that_ends_in_time_costs_nothing(self):
        tests = results({"a": "passed", "b": "failed"})
        api = CiApi([run_view("unstable", tests)], [http_error(500)] * 4 + [TimeoutError()] + [http_error(429)] + [tests])
        self.assertEqual(self.outcomes(api, ["a", "b"]), {"a": ("PASSED", ""), "b": ("FAILED", "")})

    def test_one_refusal_is_tried_again(self):
        tests = results({"a": "passed"})
        api = CiApi([run_view("passed", tests)], [http_error(401, "token_not_yet_valid"), tests])
        self.assertEqual(self.outcomes(api, ["a"]), {"a": ("PASSED", "")})

    def test_what_was_read_before_an_outage_is_kept(self):
        full = results({"a": "passed", "b": "passed"})
        got = self.outcomes(CiApi([run_view("passed", full)], [full[:1], http_error(500)]), ["a", "b"])
        self.assertEqual(got, {"a": ("PASSED", ""), "b": ("REPORTING_ERROR", "results_unavailable")})

    def test_an_empty_list_from_before_an_outage_proves_nothing(self):
        got = self.outcomes(CiApi([run_view("error")], [[], http_error(500)]), ["a"])
        self.assertEqual(got, {"a": ("REPORTING_ERROR", "results_unavailable")})


class DelayedResults(Base):
    def test_results_published_after_the_run_ended_are_waited_for(self):
        tests = results({"a": "passed", "b": "failed"})
        api = CiApi([run_view("unstable", tests)], [[], [], tests[:1], tests])
        self.assertEqual(self.outcomes(api, ["a", "b"]), {"a": ("PASSED", ""), "b": ("FAILED", "")})
        self.assertEqual(api.reads["tests"], 4)

    def test_the_wait_is_bounded(self):
        api = CiApi([run_view("passed", results({"a": "passed"}))], [[]])
        self.judge(api, ["a"])
        self.assertLessEqual(api.clock.now - 1000, v.RESULTS_WAIT_SECONDS + v.RESULTS_POLL_SECONDS)
        self.assertLessEqual(api.reads["tests"], v.RESULTS_WAIT_SECONDS // v.RESULTS_POLL_SECONDS + 1)

    def test_a_result_that_is_still_open_is_waited_for(self):
        done = results({"a": "passed"})
        api = CiApi([run_view("passed", done)], [results({"a": "running"}), done])
        self.assertEqual(self.outcomes(api, ["a"]), {"a": ("PASSED", "")})

    def test_a_missing_copy_of_a_replicated_playbook_is_waited_for(self):
        both = [result("a", n=1), result("a", "failed", n=2)]
        api = CiApi([run_view("unstable", both)], [both[:1], both])
        self.assertEqual(self.outcomes(api, ["a"]), {"a": ("FAILED", "")})


class NeverExecuted(Base):
    """NOT_RUN with a retryable cause: only with proof."""

    def test_a_run_that_ended_before_any_test_started(self):
        for status in ("error", "failed"):
            got = self.judge(CiApi([run_view(status)], [[]]), ["a", "zh-CN/a"])
            for verdict in got.values():
                self.assertEqual((verdict.outcome, verdict.cause), ("NOT_RUN", "never_started"), status)
                self.assertIn(verdict.cause, v.RETRY_CAUSES)

    def test_the_run_must_agree_that_no_test_ran(self):
        # An empty list next to counts of tests that ran: the results are
        # missing, the tests are not.
        ran = run_view("error", results({"a": "passed", "b": "did_not_finish"}))
        self.assertEqual(set(self.outcomes(CiApi([ran], [[]]), ["a", "b"]).values()), {("REPORTING_ERROR", "no_result")})
        # Counts that say none of them ran are proof.
        none = run_view("error", results({"a": "not_run", "b": "not_run"}))
        self.assertEqual(set(self.outcomes(CiApi([none], [[]]), ["a", "b"]).values()), {("NOT_RUN", "never_started")})

    def test_a_test_recorded_as_not_run(self):
        tests = results({"a": "passed", "b": "not_run"})
        self.assertEqual(self.outcomes(CiApi([run_view("unstable", tests)], [tests]), ["a", "b"]),
                         {"a": ("PASSED", ""), "b": ("NOT_RUN", "never_ran")})

    def test_a_refused_start_never_ran_and_an_unconfirmed_one_may_have(self):
        refused = v.resolve("playbook-a", v.read_evidence({}, "", ["playbook-a"]))
        self.assertEqual((refused.outcome, refused.cause), ("NOT_RUN", "never_started"))
        lost = v.resolve("playbook-a", v.read_evidence({}, "", ["playbook-a"], unconfirmed=True))
        self.assertEqual((lost.outcome, lost.cause), ("REPORTING_ERROR", "start_unconfirmed"))

    def test_a_cancelled_run_is_not_run_but_never_retried(self):
        self.assertEqual(self.outcomes(CiApi([run_view("cancelled")], [[]]), ["a"]), {"a": ("NOT_RUN", "run_cancelled")})
        tests = results({"a": "passed", "b": "did_not_finish", "c": "not_run"})
        self.assertEqual(self.outcomes(CiApi([run_view("cancelled", tests)], [tests]), ["a", "b", "c"]),
                         {"a": ("PASSED", ""), "b": ("INTERRUPTED", "did_not_finish"), "c": ("NOT_RUN", "run_cancelled")})
        self.assertNotIn("run_cancelled", v.RETRY_CAUSES)

    def test_only_two_causes_are_retried(self):
        self.assertEqual(set(v.RETRY_CAUSES), {"never_started", "never_ran"})


class Interrupted(Base):
    def test_completed_results_stand_beside_an_interrupted_one(self):
        tests = results({"a": "passed", "b": "failed", "c": "did_not_finish", "d": "not_run"})
        self.assertEqual(self.outcomes(CiApi([run_view("failed", tests)], [tests]), ["a", "b", "c", "d"]),
                         {"a": ("PASSED", ""), "b": ("FAILED", ""), "c": ("INTERRUPTED", "did_not_finish"),
                          "d": ("NOT_RUN", "never_ran")})
        self.assertNotIn("did_not_finish", v.RETRY_CAUSES)

    def test_a_run_that_was_not_seen_to_end_is_read_once_and_guessed_at_never(self):
        tests = results({"a": "passed", "b": "running", "c": "not_run"})
        api = CiApi([run_view("running", tests)], [tests])
        self.assertEqual(self.outcomes(api, ["a", "b", "c", "d"]),
                         {"a": ("PASSED", ""), **dict.fromkeys("bcd", ("REPORTING_ERROR", "run_not_ended"))})
        self.assertEqual(api.reads["tests"], 1)
        queued = self.outcomes(CiApi([run_view("queued")], [[]]), ["a"])
        self.assertEqual(queued, {"a": ("REPORTING_ERROR", "run_not_ended")})


class SeveralResults(Base):
    def test_a_replicated_playbook_passes_only_when_every_copy_did(self):
        for second, expected in (("passed", ("PASSED", "")), ("failed", ("FAILED", "")),
                                 ("did_not_finish", ("INTERRUPTED", "did_not_finish")),
                                 ("not_run", ("NOT_RUN", "partly_ran"))):
            tests = [result("a", n=1), result("a", second, n=2)]
            self.assertEqual(self.outcomes(CiApi([run_view("unstable", tests)], [tests]), ["a"]), {"a": expected}, second)
        self.assertNotIn("partly_ran", v.RETRY_CAUSES)

    def test_a_failure_the_results_do_not_show_is_not_a_pass(self):
        tests = [result("a", n=1)]
        run = run_view("unstable", tests + [result("a", "failed", n=2)])
        self.assertEqual(self.outcomes(CiApi([run], [tests]), ["a"]), {"a": ("REPORTING_ERROR", "results_incomplete")})

    def test_a_missing_playbook_does_not_cast_doubt_on_the_others(self):
        tests = results({"a": "passed", "b": "failed"})
        got = self.outcomes(CiApi([run_view("unstable", tests)], [tests[:1]]), ["a", "b"])
        self.assertEqual(got, {"a": ("PASSED", ""), "b": ("REPORTING_ERROR", "no_result")})

    def test_a_row_listed_twice_counts_once_and_the_newest_stands(self):
        first = result("a", "did_not_finish", recorded_at="2026-12-28T02:00:00Z")
        again = dict(first, outcome="passed", recorded_at="2026-12-28T02:05:00Z")
        for rows in ([first, again], [again, first]):
            verdict = self.judge(CiApi([run_view("passed", [again])], [rows]), ["a"])["a"]
            self.assertEqual((verdict.outcome, len(verdict.tests)), ("PASSED", 1))

    def test_a_native_retry_stands_for_the_attempts_it_replaced(self):
        # The API lists only the attempt that counts...
        retried = result("a", n=2, attempt=2, retry_of="sess-1-job-0", flaky=True)
        verdict = self.judge(CiApi([run_view("passed", [retried])], [[retried]]), ["a"])["a"]
        self.assertEqual(verdict.outcome, "PASSED")
        self.assertTrue(verdict.tests[0]["flaky"])
        # ...and an earlier one, were it listed, would not count against it.
        earlier = result("a", "failed", execution_id="sess-1-job-0")
        rows = [earlier, retried]
        self.assertEqual(self.judge(CiApi([run_view("passed", [retried])], [rows]), ["a"])["a"].outcome, "PASSED")
        # A launcher's own name for the retry's session is still the playbook's...
        rows = [dict(retried, group="playbook-a #22 retry 1"), result("a-b")]
        got = self.outcomes(CiApi([run_view("passed", rows)], [rows]), ["a", "a-b", "a-c"])
        self.assertEqual((got["a"], got["a-b"], got["a-c"][0]), (("PASSED", ""), ("PASSED", ""), "REPORTING_ERROR"))
        # A retry that failed too is a failure.
        rows = [dict(retried, outcome="failed", flaky=False)]
        self.assertEqual(self.judge(CiApi([run_view("unstable", rows)], [rows]), ["a"])["a"].outcome, "FAILED")


class Summary(unittest.TestCase):
    def summary(self, verdict):
        return v.make_summary("foo", "linux", verdict)

    def test_the_rows_keep_the_dashboard_schema(self):
        for verdict, success, skipped in (
                (v.Verdict("PASSED", tests=(result("foo"),)), True, False),
                (v.Verdict("FAILED", tests=(result("foo", "failed", error="secret output"),)), False, False),
                (v.Verdict("NOT_RUN", "never_ran", "why"), False, True),
                (v.Verdict("REPORTING_ERROR", "no_result", "why"), False, True)):
            doc = self.summary(verdict)
            (row,) = doc["results"]
            self.assertEqual((row["success"], row["skipped"], row["status"], row["test_id"]),
                             (success, skipped, verdict.outcome, "foo"))
            self.assertEqual(bool(row["error_message"]), not success)
            # Artifacts of a public repository are public: no test output in them.
            self.assertNotIn("secret output", str(doc))

    def test_counts_are_the_playbooks_own_and_never_invented(self):
        doc = self.summary(v.Verdict("FAILED", tests=(result("foo", n=1), result("foo", "error", n=2))))
        self.assertEqual((doc["total_tests"], doc["passed"], doc["failed"], doc["skipped"]), (2, 1, 1, 0))
        doc = self.summary(v.Verdict("REPORTING_ERROR", "results_unavailable", "HTTP 500"))
        self.assertEqual((doc["total_tests"], doc["failed"]), (0, 0))
        self.assertEqual((doc["cause"], doc["infrastructure_reason"]), ("results_unavailable", "HTTP 500"))

    def test_the_link_opens_the_result_that_decided(self):
        good, bad = result("foo", n=1), result("foo", "failed", n=2)
        url = v.test_url("https://p", "r1", v.Verdict("FAILED", tests=(good, bad)))
        self.assertEqual(url, f"https://p/#/runs/r1?tab=tests&exec={bad['execution_id']}&presentation=page")
        self.assertEqual(v.test_url("https://p", "r1", v.Verdict("NOT_RUN")), "")


class NoBuildAddress(unittest.TestCase):
    def test_nothing_reads_or_needs_the_address_of_a_build(self):
        root = Path(__file__).resolve().parent.parent
        files = [*root.glob("scripts/orchestrai_*"), root / "workflows" / "test-playbooks-orchestrai.yml",
                 root / "workflows" / "orchestrai-pr-command.yml"]
        for path in files:
            text = path.read_text(encoding="utf-8")
            for word in ("pipeline_url", "BUILD_URL", "build_url", "consoleText", "progressiveText", "api/json"):
                self.assertNotIn(word, text, path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
