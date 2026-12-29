# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT
"""
A stand-in for the OrchestrAI CI API, for the tests of what reads it.

It answers at the HTTP level (orchestrai_trigger.http_json), so the real
retrying, refusing and parsing run. The run view has the fields the CI API
documents and never the address of a build. Time is a clock the code's own
sleeps move, so a test of a ten-minute wait takes no time.
"""
import contextlib
import os
import sys
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import orchestrai_trigger as trigger  # noqa: E402
from orchestrai_keys import group_id  # noqa: E402

RUN_ID = "11111111-2222-3333-4444-555555555555"
PORTAL = "https://portal.example"
CP_ENV = {"ORCHESTRAI_V2_CI_API_URL": "https://cp.example/ci/v1", "ORCHESTRAI_V2_OIDC_AUDIENCE": PORTAL,
          "ORCHESTRAI_V2_PORTAL_URL": PORTAL, "ORCHESTRAI_V2_WORKSPACE": "ws",
          "ACTIONS_ID_TOKEN_REQUEST_URL": "https://oidc.example/token?x=1",
          "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req"}
COUNT_OF = {"passed": "passed", "failed": "failed", "timed_out": "failed", "error": "errors",
            "skipped": "skipped", "did_not_finish": "did_not_finish", "not_run": "not_run"}


def result(key, outcome="passed", n=0, **fields):
    """One row of GET /runs/{id}/tests. Every playbook runs the same test."""
    session = f"sess-{abs(hash((key, n))) % 10 ** 12}"
    return {"execution_id": f"{session}-job-0", "test_id": "runner", "name": "L4-sys/playbooks/sys_func-playbook_runner",
            "path": "L4-sys/playbooks/sys_func-playbook_runner", "outcome": outcome,
            "exit_code": 0 if outcome == "passed" else 1, "error": None, "recorded_at": "2026-12-28T02:00:00Z",
            "suite": session, "job_id": f"{session}-job-0", "group": group_id(key),
            "attempt": 1, "retry_of": None, "flaky": False, **fields}


def results(outcomes):
    """Rows for {member key: outcome}."""
    return [result(key, outcome) for key, outcome in outcomes.items()]


def run_view(status, tests=(), **fields):
    """GET /runs/{id}: the counts agree with tests unless fields say otherwise."""
    outcomes = [t["outcome"] for t in tests]
    summary = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0, "running": 0, "total": len(outcomes)}
    for outcome in outcomes:
        name = COUNT_OF.get(outcome, "running")
        summary[name] = summary.get(name, 0) + 1
    failed = summary["failed"] + summary["errors"]
    left = summary.get("did_not_finish", 0) + summary.get("not_run", 0)
    return {"id": RUN_ID, "url": f"{PORTAL}/#/runs/{RUN_ID}?presentation=page", "status": status,
            "pipeline_status": status, "terminal": status in trigger.TERMINAL,
            "tests_status": "failed" if failed else "incomplete" if left else "passed" if outcomes else "unknown",
            "tests_summary": summary if outcomes else None, "verdict": "pending",
            "queued_at": "2026-12-28T01:00:00Z", "started_at": "2026-12-28T01:00:00Z", "finished_at": None, **fields}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class CiApi:
    """runs and tests are what successive reads of each answer; the last one
    repeats. An answer is a value, (status, body) for an HTTP error, or an
    exception to raise."""

    def __init__(self, runs, tests=()):
        self.answers = {"run": list(runs), "tests": list(tests)}
        self.reads = {"run": 0, "tests": 0}
        self.clock = Clock()

    def __call__(self, method, url, headers, body=None):
        if url.startswith("https://oidc.example/"):
            return 200, {"value": "oidc-jwt"}
        assert method == "GET" and headers["Authorization"] == "Bearer oidc-jwt", (method, url)
        kind = {f"/runs/{RUN_ID}": "run", f"/runs/{RUN_ID}/tests": "tests"}[url.split("/ci/v1", 1)[1]]
        queue = self.answers[kind]
        self.reads[kind] += 1
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return answer
        if kind == "run":
            return 200, {"api_version": "v1", "run": answer}
        return 200, {"api_version": "v1", "run_id": RUN_ID, "tests": answer, "total": len(answer)}

    @contextlib.contextmanager
    def installed(self, **env):
        with mock.patch.object(trigger, "http_json", self), \
                mock.patch.object(trigger.time, "sleep", self.clock.sleep), \
                mock.patch.object(trigger.time, "monotonic", self.clock.monotonic), \
                mock.patch.dict(os.environ, {**CP_ENV, **env}):
            yield self


def http_error(status, code="", message=""):
    return status, {"error": {"code": code, "message": message}, "request_id": "req-1"}
