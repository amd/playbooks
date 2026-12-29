#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""
Each playbook's verdict, from OrchestrAI's own record of the run
================================================================

A batch is one OrchestrAI run with one plan session per playbook. All of them
execute the same catalog test, so a result says which playbook it belongs to
only by its session's name, the CI API's `group`:

    GET /runs/{id}         {status, terminal, tests_status, tests_summary, ...}
    GET /runs/{id}/tests   [{execution_id, group: "playbook-<id>", outcome,
                             attempt, retry_of, flaky, ...}]

(a localized playbook's group is playbook-<locale>-<id>, orchestrai_keys.py).
read_evidence() reads both once per poll for the whole batch, and waits a
bounded time for results that are published a little after the run ends;
resolve() then judges one playbook from them. orchestrai_batch_verdict.py calls
them; nothing here runs on its own.

The verdicts
------------
PASSED           its test executed and passed
FAILED           its test executed and failed (or could not reach a verdict)
NOT_RUN          its test certainly never executed: OrchestrAI recorded it as
                 not run, or the run ended before any test started
INTERRUPTED      its test started and did not finish
REPORTING_ERROR  we do not know: the results could not be read, or hold none
                 that names this playbook

REPORTING_ERROR is never a guess at one of the others. An empty answer, a
missing group, a timeout, a 403 or a 5xx says something about the reporting,
not about the playbook, so it fails the gate and never starts hardware again.

Only RETRY_CAUSES may be run again automatically: the causes that prove the
playbook never executed.
"""

import time
import urllib.parse
from typing import NamedTuple

import orchestrai_trigger as trigger

PASSED, FAILED = "PASSED", "FAILED"
NOT_RUN, INTERRUPTED = "NOT_RUN", "INTERRUPTED"
REPORTING_ERROR = "REPORTING_ERROR"

# "This playbook produced no result" rather than "this playbook failed".
INFRA_STATUSES = (NOT_RUN, INTERRUPTED)

# Why a playbook has no PASSED or FAILED, as `cause` in batch.json.
CAUSE_NEVER_STARTED = "never_started"      # no run, or it ended before any test started
CAUSE_NEVER_RAN = "never_ran"              # OrchestrAI recorded its test as not run
CAUSE_RUN_CANCELLED = "run_cancelled"      # not run because someone cancelled the run
CAUSE_SKIPPED = "skipped"                  # the plan or the test skipped it
CAUSE_PARTLY_RAN = "partly_ran"            # some of its tests ran, others never did
CAUSE_DID_NOT_FINISH = "did_not_finish"    # cut off: a hang, a time limit or a lost machine
CAUSE_UNAVAILABLE = "results_unavailable"  # the CI API did not give the results
CAUSE_NO_GROUP = "no_group"                # results that do not say whose they are
CAUSE_NO_RESULT = "no_result"              # readable results, none for this playbook
CAUSE_INCOMPLETE = "results_incomplete"    # the run counts failures its results do not show
CAUSE_NOT_ENDED = "run_not_ended"          # the run may still be executing
CAUSE_UNCONFIRMED = "start_unconfirmed"    # the start got no answer: a run may exist
CAUSE_VERDICT_ERROR = "verdict_error"      # this code failed
RETRY_CAUSES = (CAUSE_NEVER_STARTED, CAUSE_NEVER_RAN)

# The outcomes of a test, as OrchestrAI records them.
PASS_OUTCOMES = {"passed"}
FAIL_OUTCOMES = {"failed", "failure", "error", "errored", "timed_out", "timeout"}
UNFINISHED_OUTCOMES = {"did_not_finish", "running"}
UNRUN_OUTCOMES = {"not_run", "cancelled", "canceled", "aborted"}
SKIP_OUTCOMES = {"skipped"}
# These do not change any more once the run has ended.
FINAL_OUTCOMES = PASS_OUTCOMES | FAIL_OUTCOMES | {"did_not_finish"} | UNRUN_OUTCOMES | SKIP_OUTCOMES

# Results are published in the run's last steps, so they are normally there when
# it ends; wait this long for the ones that are not. The Test jobs' time limits
# leave room for it after each attempt.
RESULTS_WAIT_SECONDS = 10 * 60
RESULTS_POLL_SECONDS = 30
# How long one read retries a transient failure before the next poll.
READ_RETRY_SECONDS = 60


class Evidence(NamedTuple):
    """What OrchestrAI says about a batch's run."""
    run_id: str = ""
    unconfirmed: bool = False  # the start got no definite answer
    run: dict = None           # the run view, None when it could not be read
    tests: list = None         # its test results, None when they could not be read
    problem: str = ""          # why the last read failed, "" when it did not
    groups: tuple = ()         # the plan groups the batch expects


class Verdict(NamedTuple):
    outcome: str
    cause: str = ""
    reason: str = ""
    tests: tuple = ()  # the playbook's results that count


def _outcome(test):
    return str(test.get("outcome") or "").strip().lower()


def _group(test):
    """The plan group a result belongs to, "" when it names none. A launcher's
    own name for the session may add its counter or retry round ("playbook-foo
    #22 retry 1"); a plan group has no spaces."""
    return str(test.get("group") or "").strip().split(" ", 1)[0]


def counted(tests):
    """tests, each execution once and without the attempts a retry replaced.

    OrchestrAI lists one row per test, the attempt that counts. Should a row
    come twice, the newest stands; should an earlier attempt be listed too, the
    retry that names it (retry_of) stands for both."""
    by_execution, unnamed = {}, []
    for test in tests:
        execution = test.get("execution_id")
        if not execution:
            unnamed.append(test)
            continue
        known = by_execution.get(execution)
        if known is None or str(test.get("recorded_at") or "") >= str(known.get("recorded_at") or ""):
            by_execution[execution] = test
    replaced = {test.get("retry_of") for test in by_execution.values()} - {None, ""}
    return [test for execution, test in by_execution.items() if execution not in replaced] + unnamed


def _settled(evidence):
    """Nothing more can come: the run has ended, every group has only final
    results, and there are as many results as the run counts tests."""
    if not evidence.run or evidence.tests is None or not trigger.has_ended(evidence.run):
        return False
    tests = counted(evidence.tests)
    if len(tests) < trigger.tests_total(evidence.run)[0]:
        return False
    for group in evidence.groups:
        own = [_outcome(test) for test in tests if _group(test) == group]
        if not own or not FINAL_OUTCOMES.issuperset(own):
            return False
    return True


def _names_no_sessions(tests):
    """A Control Plane from before `group`: it will not add it while we wait."""
    return bool(tests) and not any("group" in test for test in tests)


def read_evidence(cp, run_id, groups, unconfirmed=False, wait_seconds=RESULTS_WAIT_SECONDS):
    """The run and its results, for the plan groups a batch expects.

    One read of each per poll, whatever the number of playbooks. Polls until
    the results are complete, for at most wait_seconds, and only when the run
    has ended: a run that has not (the wait before this gave up) is read once.
    What a poll could read is kept when a later one fails."""
    evidence = Evidence(run_id=run_id or "", unconfirmed=unconfirmed, groups=tuple(groups))
    if not run_id:
        return evidence
    deadline, refusals = time.monotonic() + wait_seconds, 0
    while True:
        try:
            run = trigger.get_run(cp, run_id, retry_seconds=READ_RETRY_SECONDS)
            evidence = evidence._replace(run=run or evidence.run)
            answer = trigger.api(cp, "GET", f"/runs/{urllib.parse.quote(run_id, safe='')}/tests",
                                 retry_seconds=READ_RETRY_SECONDS)
            tests = answer.get("tests")
            if not isinstance(tests, list):
                raise ValueError("the CI API's test list has no tests")
            evidence = evidence._replace(tests=[t for t in tests if isinstance(t, dict)], problem="")
            refusals = 0
        except ValueError as exc:
            refusals = refusals + 1 if isinstance(exc, trigger.Refused) else 0
            evidence = evidence._replace(problem=str(exc)[:300])
            print(f"::warning::run {run_id}: results not readable: {exc}", flush=True)
        if _settled(evidence) or time.monotonic() >= deadline or refusals >= trigger.MAX_REFUSALS:
            return evidence
        if evidence.run and not trigger.has_ended(evidence.run) and evidence.tests is not None:
            return evidence
        if not evidence.problem and _names_no_sessions(evidence.tests):
            return evidence
        time.sleep(RESULTS_POLL_SECONDS)


def nothing_executed(evidence):
    """The run is over and certainly executed no test.

    An empty result list alone never says so. The run itself must have failed
    (a run that passed, or is unstable, did execute something), and its own
    count of tests, which it keeps while they run, must hold none that ran."""
    run = evidence.run or {}
    if evidence.tests is None or evidence.tests or not trigger.has_ended(run):
        return False
    if run.get("status") not in ("failed", "error", "cancelled"):
        return False
    if str(run.get("tests_status") or "unknown").lower() not in ("unknown", "not_run", "cancelled", "incomplete"):
        return False
    total, ended = trigger.tests_total(run)
    return total == ended.get("not_run", 0)


def _judge(tests, run):
    """The verdict of a playbook's own results. A replicated playbook passes
    only when every copy did."""
    outcomes = [_outcome(test) for test in tests]
    seen = set(outcomes)
    count = lambda kinds: sum(o in kinds for o in outcomes)  # noqa: E731
    over = trigger.has_ended(run or {})
    if seen & FAIL_OUTCOMES:
        return Verdict(FAILED)
    if not over and not seen <= PASS_OUTCOMES:
        return Verdict(REPORTING_ERROR, CAUSE_NOT_ENDED,
                       f"its test is {', '.join(sorted(seen))} and the run was not seen to end")
    if seen & UNFINISHED_OUTCOMES:
        return Verdict(INTERRUPTED, CAUSE_DID_NOT_FINISH,
                       "its test started but did not finish: the batch reached its time limit "
                       "or the machine stopped responding")
    unknown = seen - FINAL_OUTCOMES
    if unknown:
        return Verdict(REPORTING_ERROR, CAUSE_NO_RESULT,
                       f"its test has no final result ({', '.join(sorted(o or 'none' for o in unknown))})")
    unrun = count(UNRUN_OUTCOMES)
    if unrun and unrun < len(outcomes):
        return Verdict(NOT_RUN, CAUSE_PARTLY_RAN, f"{unrun} of its {len(outcomes)} tests never ran")
    if unrun:
        if (run or {}).get("status") == "cancelled":
            return Verdict(NOT_RUN, CAUSE_RUN_CANCELLED, "the run was cancelled before its test started")
        return Verdict(NOT_RUN, CAUSE_NEVER_RAN, "the run ended before its test started")
    if not count(PASS_OUTCOMES):  # skipped only: never a pass
        return Verdict(NOT_RUN, CAUSE_SKIPPED, "its test was skipped")
    return Verdict(PASSED)


def resolve(group, evidence):
    """One playbook's verdict, by its plan group."""
    if not evidence.run_id:
        if evidence.unconfirmed:
            return Verdict(REPORTING_ERROR, CAUSE_UNCONFIRMED,
                           "the start of this batch's run got no definite answer; it may have run")
        return Verdict(NOT_RUN, CAUSE_NEVER_STARTED, "OrchestrAI did not accept this batch's run")
    run, tests = evidence.run, counted(evidence.tests or [])
    own = tuple(test for test in tests if _group(test) == group)
    if own:
        verdict = _judge(own, run)
        if verdict.outcome == PASSED and _hidden_failures(evidence, tests):
            verdict = Verdict(REPORTING_ERROR, CAUSE_INCOMPLETE,
                              "the run counts more failed tests than its results show, so this pass "
                              "may be only a part of the playbook's result")
        return verdict._replace(tests=own)
    # After a failed read, what an earlier one did not show may exist by now.
    if not run or evidence.tests is None or evidence.problem:
        return Verdict(REPORTING_ERROR, CAUSE_UNAVAILABLE,
                       f"OrchestrAI's results could not be read: {evidence.problem or 'no answer'}")
    status = run.get("status") or "unknown"
    if not trigger.has_ended(run):
        return Verdict(REPORTING_ERROR, CAUSE_NOT_ENDED,
                       f"the run was not seen to end (it is {status}) and has no result for this playbook")
    if nothing_executed(evidence):
        if status == "cancelled":
            return Verdict(NOT_RUN, CAUSE_RUN_CANCELLED, "the run was cancelled before any test started")
        why = trigger.failure_reason(run)
        return Verdict(NOT_RUN, CAUSE_NEVER_STARTED,
                       f"the run ended ({status}) before any test started: it got no machine, or "
                       f"preparing it failed" + (f" ({why})" if why else ""))
    unnamed = sum(not _group(test) for test in tests)
    if unnamed:
        return Verdict(REPORTING_ERROR, CAUSE_NO_GROUP,
                       f"{unnamed} of the run's {len(tests)} results do not say which playbook they are "
                       f"for (no group)")
    return Verdict(REPORTING_ERROR, CAUSE_NO_RESULT,
                   f"the run ended ({status}) with {len(tests)} results, none for this playbook")


def _hidden_failures(evidence, tests):
    """Every playbook has a result, and still the run counts more failed tests
    than the results show: a replicated playbook's failed copy is missing. (With
    a playbook missing, the failure is taken for its own: the others' stand.)"""
    if not set(evidence.groups) <= {_group(test) for test in tests}:
        return False
    ended = trigger.tests_total(evidence.run or {})[1]
    shown = sum(_outcome(test) in FAIL_OUTCOMES for test in tests)
    return ended.get("failed", 0) + ended.get("errors", 0) > shown


def make_summary(playbook, platform, verdict):
    """The playbook's test-results/<key>/summary.json.

    `results` has the row schema the website dashboard reads
    ({test_id, success, skipped, duration, error_message}, as
    run_playbook_tests.py writes it) plus `status`. It never holds a test's own
    output: artifacts of a public repository are public."""
    outcomes = [_outcome(test) for test in verdict.tests]
    passed = sum(o in PASS_OUTCOMES for o in outcomes)
    failed = sum(o in FAIL_OUTCOMES for o in outcomes)
    skipped = sum(o in SKIP_OUTCOMES | UNRUN_OUTCOMES for o in outcomes)
    known = verdict.outcome in (PASSED, FAILED)
    message = f"{passed} passed, {failed} failed, {skipped} skipped" if known else verdict.reason
    return {
        "playbook_id": playbook,
        "platform": platform,
        "total_tests": passed + failed + skipped,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "outcome": verdict.outcome,
        "infrastructure_reason": None if known else verdict.reason,
        "cause": None if known else verdict.cause,
        "reportportal_url": None,  # the CI API does not name the launch
        "results": [{
            "test_id": playbook,
            "success": verdict.outcome == PASSED,
            # Closer to "skipped" than to "failed" for a consumer that knows
            # only those two: it must not be counted as a failure.
            "skipped": not known,
            "duration": 0,
            "error_message": "" if verdict.outcome == PASSED else message,
            "status": verdict.outcome,
        }],
    }


def test_url(portal_url, run_id, verdict):
    """The OrchestrAI page of the result that decided the verdict, or ""."""
    deciding = next((t for t in verdict.tests if _outcome(t) not in PASS_OUTCOMES), None) or next(
        iter(verdict.tests), {})
    execution = deciding.get("execution_id")
    if not (portal_url and run_id and execution):
        return ""
    quote = lambda value: urllib.parse.quote(str(value), safe="")  # noqa: E731
    return f"{portal_url}/#/runs/{quote(run_id)}?tab=tests&exec={quote(execution)}&presentation=page"
