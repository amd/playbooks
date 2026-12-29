#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""
Regression tests for orchestrai_trigger.py: Control Plane submission, the
reporting switch (reportportal | api), config validation and scheduling policy.

Usage:
    python3 .github/tests/test_orchestrai_trigger.py
"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GITHUB_DIR = os.path.dirname(HERE)
SCRIPTS_DIR = os.path.join(GITHUB_DIR, "scripts")
CONFIG = os.path.join(GITHUB_DIR, "orchestrai-config.yml")
sys.path.insert(0, SCRIPTS_DIR)

import orchestrai_trigger as trigger  # noqa: E402

BATCH = {"platform": "linux", "arch": "stx", "gfx": "gfx1150",
         "tags": ["apu_stx"], "playbooks": ["gaia-agents"]}


def load_config():
    with open(CONFIG) as f:
        return yaml.safe_load(f)


CP_ENV = {"ORCHESTRAI_V2_CI_API_URL": "https://cp.example/api/ci/v1",
          "ORCHESTRAI_V2_OIDC_AUDIENCE": "https://cp.example",
          "ORCHESTRAI_V2_PORTAL_URL": "https://cp.example", "ORCHESTRAI_V2_WORKSPACE": "ws",
          "ACTIONS_ID_TOKEN_REQUEST_URL": "https://oidc.example/token?x=1",
          "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req", "GITHUB_REPOSITORY": "amd/playbooks",
          "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1"}


class FakeApi:
    """Stands in for http_json: the OIDC endpoint plus scripted CI API answers."""

    def __init__(self, *answers, oidc=()):
        self.answers, self.calls, self.oidc = list(answers), [], list(oidc)

    def __call__(self, method, url, headers, body=None):
        if url.startswith("https://oidc.example/"):
            answer = self.oidc.pop(0) if self.oidc else (200, {"value": "oidc-jwt"})
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.calls.append((method, url, headers, body))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class ControlPlaneApi(unittest.TestCase):

    def setUp(self):
        patches = [mock.patch.dict(os.environ, CP_ENV, clear=True),
                   mock.patch.object(trigger.time, "sleep"),
                   contextlib.redirect_stdout(io.StringIO()),
                   contextlib.redirect_stderr(io.StringIO())]
        for p in patches:
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        self.cp = trigger.control_plane()
        self.plan = trigger.make_plan(dict(BATCH, playbooks=["gaia-agents", "cvml"]), "refs/heads/main",
                                      load_config(), 1, "https://github.com/amd/playbooks", "a" * 40,
                                      "https://index.example")

    def start(self, fake, publisher="rp-cred", platform="linux"):
        with mock.patch.object(trigger, "http_json", fake):
            return trigger.start_run(self.cp, f"{platform}/stx", self.plan, {"install_scripts": []},
                                     platform, publisher, "a" * 40)

    def test_start_sends_one_session_per_playbook_with_oidc_and_workspace(self):
        fake = FakeApi((201, {"run": {"id": "r1"}}))
        self.assertEqual(self.start(fake), "r1")
        method, url, headers, body = fake.calls[0]
        self.assertEqual((method, url), ("POST", "https://cp.example/api/ci/v1/runs"))
        self.assertEqual(headers["Authorization"], "Bearer oidc-jwt")
        self.assertEqual(headers["X-OrchestrAI-Workspace"], "ws")
        sessions = body["plan_document"]["document"]["sessions"]
        self.assertEqual([s["name"] for s in sessions], ["playbook-gaia-agents", "playbook-cvml"])
        self.assertEqual({s["variables"]["PLAYBOOK_SHA"] for s in sessions}, {"a" * 40})
        self.assertEqual(sessions[0]["machine_tags"], ["apu_stx"])
        self.assertEqual(body["require_capacity"], "queue")

    def test_reportportal_publisher_is_required_and_api_mode_has_none(self):
        fake = FakeApi((201, {"run": {"id": "r1"}}), (201, {"run": {"id": "r2"}}))
        self.start(fake)
        self.start(fake, publisher="")
        rp = fake.calls[0][3]["plan_document"]["document"]["run_settings"]["result_publishers"][0]
        self.assertEqual((rp["credential"], rp["required"], rp["attributes"]["github_run_id"]),
                         ("rp-cred", True, "77"))
        self.assertNotIn("result_publishers", fake.calls[1][3]["plan_document"]["document"]["run_settings"])

    def test_a_device_can_run_its_playbooks_as_another(self):
        cfg = dict(load_config(), device_runs_as={"halo_box": "halo"})
        def device(arch):
            plan = trigger.make_plan(dict(BATCH, arch=arch, tags=["t"]), "refs/heads/main", cfg, 1,
                                     "https://github.com/amd/playbooks", "a" * 40, "https://index.example")
            return {(g["variables"]["PLAYBOOK_DEVICE"], tuple(g["maas_tags"])) for g in plan["groups"]}
        self.assertEqual(device("halo_box"), {("halo", ("t",))})  # machines still chosen by halo_box's tags
        self.assertEqual(device("stx"), {("stx", ("t",))})
        self.assertEqual(load_config()["device_runs_as"]["halo_box"], "halo")
        self.assertNotIn("grgh", load_config()["device_runs_as"])  # runs as itself

    def test_every_configured_device_runs_as_a_device_the_runner_accepts(self):
        # run_playbook_tests.py exits 2 on a device outside VALID_DEVICES (box SKUs),
        # before any test runs: zenith-getting-started failed that way on halo_box.
        from run_playbook_tests import VALID_DEVICES
        cfg = load_config()
        runs_as = cfg.get("device_runs_as") or {}
        devices = set(cfg["device_families"]) | set(cfg["device_to_gfx"])
        self.assertEqual({d for d in devices if runs_as.get(d, d) not in VALID_DEVICES}, set())
        # One hop only: a target that is itself remapped is never followed.
        self.assertEqual(set(runs_as.values()) & set(runs_as), set())

    def test_grgh_asks_for_its_own_image_on_each_platform(self):
        images = load_config()["device_os_images"]["grgh"]
        self.assertEqual(images, {"linux": "custom/debian-13-rex-a16-afo-v2-custom-test",
                                  "windows": "windows/windows-11-26300-9457-halo-zenith-v4-custom-test"})

    def test_halo_box_windows_asks_for_the_zenith_image_and_halo_keeps_stock(self):
        # The retail box ships Zenith Windows; plain halo runs the stock image.
        images = load_config()["device_os_images"]
        self.assertEqual(images["halo_box"],
                         {"windows": "windows/windows-11-26300-9457-halo-zenith-v4-custom-test"})
        self.assertNotIn("halo", images)

    def test_a_device_image_reaches_only_that_device_and_platform(self):
        cfg = dict(load_config(), device_os_images={"grgh": {"windows": "windows/custom-x"}})
        def sessions(arch, platform):
            plan = trigger.make_plan(dict(BATCH, arch=arch, platform=platform), "refs/heads/main", cfg, 1,
                                     "https://github.com/amd/playbooks", "a" * 40, "https://index.example")
            fake = FakeApi((201, {"run": {"id": "r1"}}))
            with mock.patch.object(trigger, "http_json", fake):
                trigger.start_run(self.cp, f"{platform}/{arch}", plan, {}, platform, "", "a" * 40)
            return {s["os_image"] for s in fake.calls[0][3]["plan_document"]["document"]["sessions"]}
        self.assertEqual(sessions("grgh", "windows"), {"windows/custom-x"})
        self.assertEqual(sessions("grgh", "linux"), {"ubuntu"})
        self.assertEqual(sessions("stx", "windows"), {"windows"})

    def test_device_sites_reach_every_session_of_that_device_only(self):
        cfg = load_config()
        # Every configured device stays in Markham.
        self.assertTrue(cfg["device_site_ids"])
        self.assertEqual({tuple(v) for v in cfg["device_site_ids"].values()},
                         {("maas-mkm-mnb", "maas-mkm-cs")})
        cfg["device_site_ids"] = {"krk": ["maas-mkm-mnb", "maas-mkm-cs"]}  # stx: any site
        krk = trigger.make_plan(dict(BATCH, arch="krk", playbooks=["gaia-agents", "cvml"]), "refs/heads/main",
                                cfg, 1, "https://github.com/amd/playbooks", "a" * 40, "https://index.example")
        self.assertEqual({tuple(g["site_ids"]) for g in krk["groups"]}, {("maas-mkm-mnb", "maas-mkm-cs")})
        stx = trigger.make_plan(BATCH, "refs/heads/main", cfg, 1, "https://github.com/amd/playbooks",
                                "a" * 40, "https://index.example")
        self.assertNotIn("site_ids", stx["groups"][0])
        fake = FakeApi((201, {"run": {"id": "r1"}}), (201, {"run": {"id": "r2"}}))
        with mock.patch.object(trigger, "http_json", fake):
            trigger.start_run(self.cp, "linux/krk", krk, {}, "linux", "", "a" * 40)
            trigger.start_run(self.cp, "linux/stx", stx, {}, "linux", "", "a" * 40)
        sessions = [c[3]["plan_document"]["document"]["sessions"] for c in fake.calls]
        self.assertEqual({tuple(s["site_ids"]) for s in sessions[0]}, {("maas-mkm-mnb", "maas-mkm-cs")})
        self.assertNotIn("site_ids", sessions[1][0])

    def test_windows_image_override(self):
        fake = FakeApi((201, {"run": {"id": "r1"}}))
        with mock.patch.dict(os.environ, {"ORCHESTRAI_V2_WINDOWS_IMAGE": "windows/win11-x"}):
            self.start(fake, platform="windows")
        document = fake.calls[0][3]["plan_document"]["document"]
        self.assertEqual({s["os_image"] for s in document["sessions"]}, {"windows/win11-x"})
        # A run-level image would override every session's own (device_os_images).
        self.assertNotIn("os_image", document["run_settings"])

    def test_lost_start_is_retried_with_the_same_idempotency_key(self):
        fake = FakeApi(OSError("reset"), (503, None), (201, {"run": {"id": "r1"}}))
        self.assertEqual(self.start(fake), "r1")
        keys = {c[2]["Idempotency-Key"] for c in fake.calls}
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(len(keys), 1)

    def test_only_a_definite_answer_is_a_refusal(self):
        with mock.patch.object(trigger, "API_RETRY_SECONDS", 0):
            with self.assertRaises(ValueError) as lost:
                self.start(FakeApi((503, None)))
            with self.assertRaises(trigger.Refused):
                self.start(FakeApi((403, {"error": {"code": "no_matching_rule"}})))
            with self.assertRaises(ValueError) as unreadable:
                self.start(FakeApi((201, None)))  # it may have started
        self.assertNotIsInstance(lost.exception, trigger.Refused)
        self.assertNotIsInstance(unreadable.exception, trigger.Refused)

    def test_a_refused_replay_of_a_lost_start_is_not_a_refusal(self):
        # The first POST may have started the run; the replay's 4xx says
        # nothing about it, so the batch must stay unconfirmed.
        for first in (OSError("reset"), (503, None),
                      (409, {"error": {"code": "idempotency_in_progress"}})):
            with self.subTest(first=first), self.assertRaises(ValueError) as caught:
                self.start(FakeApi(first, (422, {"error": {"code": "invalid_request"}})))
            self.assertNotIsInstance(caught.exception, trigger.Refused)

    def test_a_token_that_github_did_not_issue_is_retried_and_sends_nothing(self):
        # A network error or a 5xx from GitHub's token endpoint: nothing reached
        # the CI API, so the call is retried, and a later refusal is definite.
        fake = FakeApi((403, {"error": {"code": "no_matching_rule"}}),
                       oidc=[urllib.error.URLError("refused"), (503, None), OSError("reset")])
        with self.assertRaises(trigger.Refused):
            self.start(fake)
        self.assertEqual(len(fake.calls), 1)
        with mock.patch.object(trigger, "API_RETRY_SECONDS", 0), \
                self.assertRaisesRegex(ValueError, "OIDC token request failed"):
            self.start(FakeApi(oidc=[urllib.error.URLError("refused")]))

    def test_a_token_blip_is_retried_within_the_call(self):
        # The call itself retries: the wait never sees the blip as a failed poll.
        fake = FakeApi((200, {"run": {"id": "a", "status": "passed"}}),
                       oidc=[urllib.error.URLError("dns")])
        err = io.StringIO()
        with mock.patch.object(trigger, "http_json", fake), contextlib.redirect_stderr(err):
            self.assertEqual(trigger.await_run(self.cp, "x/a", "a", 3600, 3600)["status"], "passed")
        self.assertNotIn("status unavailable", err.getvalue())
        self.assertEqual(len(fake.calls), 1)

    def test_cancel_goes_on_after_any_error_on_one_run(self):
        calls = []
        def api(cp, method, path, *args, **kwargs):
            calls.append(path)
            if "/r1/" in path:
                raise RuntimeError("boom")
            return {}
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"RUN_IDS": "r1 r2"}), \
                mock.patch.object(trigger, "api", api), contextlib.redirect_stderr(err):
            trigger.cancel_main()
        self.assertEqual(calls, ["/runs/r1/cancel", "/runs/r2/cancel"])
        self.assertIn("run r1 was not cancelled: boom", err.getvalue())

    def test_cancel_gives_up_on_one_run_in_time_to_cancel_the_next(self):
        clock = iter(range(0, 10_000, 30))
        fake = FakeApi(*[(503, None)] * 3, (202, {"run": {"id": "r2"}}))
        with mock.patch.dict(os.environ, {"RUN_IDS": "r1 r2"}), \
                mock.patch.object(trigger, "http_json", fake), \
                mock.patch.object(trigger, "API_RETRY_SECONDS", 600), \
                mock.patch.object(trigger.time, "monotonic", lambda: next(clock)):
            trigger.cancel_main()
        self.assertEqual(fake.calls[-1][1], "https://cp.example/api/ci/v1/runs/r2/cancel")

    def test_cancel_with_an_empty_2xx_body_is_a_success(self):
        # The cancel endpoint may answer 202/204 with no body: that is a cancel.
        fake = FakeApi((202, None), (204, None))
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"RUN_IDS": "r1 r2"}), \
                mock.patch.object(trigger, "http_json", fake), contextlib.redirect_stderr(err):
            trigger.cancel_main()
        self.assertEqual(len(fake.calls), 2)
        self.assertNotIn("not cancelled", err.getvalue())
        self.assertIn("run r1: cancel requested", err.getvalue())

    def test_cancel_asks_for_every_run_and_a_refusal_only_warns(self):
        fake = FakeApi((403, {"error": {"code": "forbidden"}}), (202, {"run": {"id": "r2"}}))
        with mock.patch.dict(os.environ, {"RUN_IDS": "r1 r2"}), \
                mock.patch.object(trigger, "http_json", fake):
            trigger.cancel_main()
        self.assertEqual([(c[0], c[1]) for c in fake.calls],
                         [("POST", "https://cp.example/api/ci/v1/runs/r1/cancel"),
                          ("POST", "https://cp.example/api/ci/v1/runs/r2/cancel")])

    def test_a_refusal_is_not_retried_and_reports_code_and_request_id(self):
        fake = FakeApi((403, {"error": {"code": "no_matching_rule", "message": "no rule"},
                              "request_id": "abc"}))
        with self.assertRaisesRegex(ValueError, "403 no_matching_rule: no rule.*request_id=abc"):
            self.start(fake)
        self.assertEqual(len(fake.calls), 1)

    def wait(self, *answers, acquire=6 * 3600, execution=8 * 3600):
        """(await_run's answer, its log lines, seconds waited); time is faked."""
        clock, err = [0.0], io.StringIO()

        def sleep(seconds):
            clock[0] += seconds
        self.fake = FakeApi(*answers)
        with mock.patch.object(trigger, "http_json", self.fake), contextlib.redirect_stderr(err), \
                mock.patch.object(trigger.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(trigger.time, "sleep", sleep):
            run = trigger.await_run(self.cp, "x/a", "a", acquire, execution)
        return run, [line.strip() for line in err.getvalue().splitlines()], clock[0]

    @staticmethod
    def view(status, **fields):
        return 200, {"run": {"id": "a", "status": status, "terminal": status in trigger.TERMINAL, **fields}}

    def test_a_run_ends_when_the_control_plane_says_so_without_any_build_address(self):
        for status in sorted(trigger.TERMINAL):
            run, lines, _ = self.wait(self.view("running"), self.view(status))
            self.assertEqual(run["status"], status)
            self.assertFalse([line for line in lines if "::error::" in line], lines)
        # terminal is the CI API's own word for it, whatever the status is called.
        run, _, _ = self.wait((200, {"run": {"id": "a", "status": "expired", "terminal": True}}))
        self.assertEqual(run["status"], "expired")

    def test_a_run_that_could_not_start_says_why(self):
        run, lines, _ = self.wait(self.view("queued"), self.view("error", error="no image", tests_summary={"errors": 2}))
        self.assertEqual(run["status"], "error")
        self.assertIn("x/a: run a ended error: error=no image", lines)

    def test_the_wait_says_what_the_run_does_as_it_changes(self):
        queued = self.view("queued", url="https://portal/#/runs/a", queued_at="2026-11-26T22:00:00Z")
        # 22 polls queued, 30 s apart: 10.5 min.
        _, lines, _ = self.wait(*[queued] * 22, self.view("running"),
                                self.view("running", tests_summary={"passed": 4, "failed": 1, "running": 1, "total": 24}),
                                self.view("running", tests_summary={"passed": 4, "failed": 1, "running": 1, "total": 24}),
                                self.view("unstable", tests_summary={"passed": 22, "failed": 1, "errors": 1, "total": 24}))
        queued_lines = [line for line in lines if "queued" in line]
        # The first poll, with the link, then again only once 10 min have passed.
        self.assertEqual(len(queued_lines), 2, lines)
        self.assertTrue(queued_lines[0].endswith("https://portal/#/runs/a"))
        self.assertNotIn("https://", queued_lines[1])
        self.assertEqual(lines[2:], ["x/a: running", "x/a: running: 5/24 tests done (4 passed, 1 failed)",
                                     "x/a: unstable: 24/24 tests done (22 passed, 1 failed, 1 errors)",
                                     "x/a: run a ended unstable"])

    def test_the_wait_for_machines_and_the_execution_have_their_own_limits(self):
        run, lines, waited = self.wait(*[self.view("queued")] * 1000, acquire=3600, execution=7200)
        self.assertIsNone(run)
        self.assertIn("did not start in time (60 min); it may still be active", lines[-1])
        self.assertLess(waited, 3600 + 120)
        # The execution's time starts when it does, not with the wait for machines.
        run, lines, waited = self.wait(*[self.view("queued")] * 100, *[self.view("running")] * 1000,
                                       acquire=3600, execution=7200)
        self.assertIsNone(run)
        self.assertIn("did not end in time (120 min)", lines[-1])
        self.assertAlmostEqual(waited, 100 * 30 + 7200, delta=120)

    def test_an_outage_does_not_end_the_wait_but_repeated_refusals_do(self):
        down = [(503, {"error": {"code": "unavailable"}})] * 60
        run, _, _ = self.wait(self.view("running"), *down, self.view("passed"))
        self.assertEqual(run["status"], "passed")
        refused = (403, {"error": {"code": "insufficient_scope"}})
        run, _, _ = self.wait(self.view("running"), refused, self.view("running"), refused, self.view("passed"))
        self.assertEqual(run["status"], "passed")
        run, lines, waited = self.wait(self.view("running"), *[refused] * 3)
        self.assertIsNone(run)
        self.assertIn("cannot be read", lines[-1])
        self.assertLess(waited, 300)


class RunProgress(unittest.TestCase):

    NOW = trigger.datetime.datetime(2026, 11, 26, 22, 47, tzinfo=trigger.datetime.timezone.utc)

    def test_a_queued_run_counts_its_wait_from_when_it_was_queued(self):
        # A Test job held back by max-parallel still shows the run's whole wait.
        run = {"status": "queued", "queued_at": "2026-11-26T21:59:59.123456Z"}
        self.assertEqual(trigger.run_progress(run, now=self.NOW), "queued (waiting for machines), 47 min so far")

    def test_the_link_is_the_runs_page_from_either_field(self):
        self.assertEqual(trigger.run_progress({"status": "running", "url": "https://p/a"}, show_link=True),
                         "running https://p/a")
        self.assertEqual(trigger.run_progress({"status": "running", "portal_url": "https://p/b"}, show_link=True),
                         "running https://p/b")
        self.assertEqual(trigger.run_progress({"status": "running", "url": "https://p/a"}), "running")

    def test_any_fraction_of_a_second_is_read_on_any_python(self):
        for stamp in ("2026-11-26T21:59:59.12345Z", "2026-11-26T21:59:59.123456789Z", "2026-11-26T21:59:59+00:00"):
            self.assertEqual(trigger.run_progress({"status": "queued", "queued_at": stamp}, now=self.NOW),
                             "queued (waiting for machines), 47 min so far", stamp)

    def test_without_a_link_in_the_run_the_portal_page_is_built(self):
        cp = {"portal_url": "https://portal.example"}
        self.assertEqual(trigger.run_progress({"id": "r 1", "status": "running"}, show_link=True, cp=cp),
                         "running https://portal.example/#/runs/r%201?presentation=page")

    def test_an_unreadable_queued_at_is_left_out(self):
        for stamp in ("soon", "2026-11-26T16:59:59-05:00", "2026-11-26T21:59:59"):
            self.assertEqual(trigger.run_progress({"status": "queued", "queued_at": stamp}, now=self.NOW),
                             "queued (waiting for machines)", stamp)
        self.assertEqual(trigger.run_progress({}), "unknown")


class ReportingSwitch(unittest.TestCase):
    """reportportal adds the required ReportPortal publisher; api does not."""

    def run_main(self, reporting, credential="playbooks-reportportal"):
        env = {**CP_ENV, "BATCHES_JSON": json.dumps({"linux/stx": BATCH}),
               "ORCHESTRAI_ROCM_MULTI_ARCH_INDEX_URL": "https://index.example",
               "ORCHESTRAI_THEROCK_URL": "https://therock.example/t.tar.gz",
               "ORCHESTRAI_PLAYBOOK_SHA": "a" * 40,
               "ORCHESTRAI_REPORTING": reporting, "ORCHESTRAI_V2_RP_CREDENTIAL": credential}
        start = mock.Mock(return_value="r1")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["trigger", "--config", CONFIG]), \
                mock.patch.object(trigger, "start_run", start), \
                mock.patch.object(trigger, "await_run", side_effect=AssertionError("Detect must not wait")), \
                contextlib.redirect_stderr(io.StringIO()):
            trigger.main()
        return start.call_args.args[5]

    def test_reportportal_is_the_default_and_exports(self):
        self.assertEqual(self.run_main(""), "playbooks-reportportal")
        self.assertEqual(self.run_main("reportportal"), "playbooks-reportportal")

    def test_api_keeps_results_in_orchestrai(self):
        self.assertEqual(self.run_main("api"), "")

    def test_the_tested_commit_is_handed_on_for_retries(self):
        env = {**CP_ENV, "BATCHES_JSON": json.dumps({"linux/stx": BATCH}),
               "ORCHESTRAI_ROCM_MULTI_ARCH_INDEX_URL": "https://index.example",
               "ORCHESTRAI_THEROCK_URL": "https://therock.example/t.tar.gz",
               "ORCHESTRAI_PLAYBOOK_REPO": "https://github.com/x/playbooks.git",
               "ORCHESTRAI_PLAYBOOK_REF": "main", "ORCHESTRAI_REPORTING": "api"}
        with tempfile.NamedTemporaryFile("r") as out:
            with mock.patch.dict(os.environ, {**env, "GITHUB_OUTPUT": out.name}, clear=True), \
                    mock.patch.object(sys, "argv", ["trigger", "--config", CONFIG]), \
                    mock.patch.object(trigger, "start_run", mock.Mock(return_value="r1")), \
                    mock.patch.object(trigger, "resolve_sha", return_value="b" * 40) as resolve, \
                    contextlib.redirect_stderr(io.StringIO()):
                trigger.main()
            outputs = dict(line.split("=", 1) for line in out.read().splitlines())
        resolve.assert_called_once_with("https://github.com/x/playbooks.git", "main")
        self.assertEqual((outputs["playbook_repo"], outputs["playbook_sha"]),
                         ("https://github.com/x/playbooks.git", "b" * 40))

    def test_a_batch_whose_start_may_have_happened_is_unconfirmed(self):
        env = {**CP_ENV, "BATCHES_JSON": json.dumps({"linux/ok": BATCH, "linux/no": BATCH, "linux/lost": BATCH}),
               "ORCHESTRAI_ROCM_MULTI_ARCH_INDEX_URL": "https://index.example",
               "ORCHESTRAI_THEROCK_URL": "https://therock.example/t.tar.gz",
               "ORCHESTRAI_PLAYBOOK_SHA": "a" * 40, "ORCHESTRAI_REPORTING": "api"}
        answers = {"linux/ok": "r1", "linux/no": trigger.Refused("HTTP 403"),
                   # e.g. the OIDC token could not be refreshed to replay a lost POST
                   "linux/lost": ValueError("OIDC token request failed")}
        def start(cp, bid, *_):
            if isinstance(answers[bid], Exception):
                raise answers[bid]
            return answers[bid]
        err = io.StringIO()
        with tempfile.NamedTemporaryFile("r") as out:
            with mock.patch.dict(os.environ, {**env, "GITHUB_OUTPUT": out.name}, clear=True), \
                    mock.patch.object(sys, "argv", ["trigger", "--config", CONFIG]), \
                    mock.patch.object(trigger, "start_run", start), \
                    contextlib.redirect_stderr(err):
                trigger.main()
            outputs = dict(line.split("=", 1) for line in out.read().splitlines())
        self.assertEqual(json.loads(outputs["run_ids"]), {"linux/ok": "r1"})
        self.assertEqual(json.loads(outputs["unconfirmed"]), ["linux/lost"])
        # Only a definite refusal is called one; an unconfirmed start says to check first.
        self.assertIn("linux/no: the Control Plane refused the run", err.getvalue())
        self.assertNotIn("linux/lost: the Control Plane refused", err.getvalue())
        self.assertIn("linux/lost: the run's start was not confirmed", err.getvalue())

    def test_each_run_is_handed_on_as_soon_as_it_starts(self):
        # A step cancelled mid-loop must still name the runs it started, or
        # nothing could cancel them.
        env = {**CP_ENV, "BATCHES_JSON": json.dumps({"linux/a": BATCH, "linux/b": BATCH}),
               "ORCHESTRAI_ROCM_MULTI_ARCH_INDEX_URL": "https://index.example",
               "ORCHESTRAI_THEROCK_URL": "https://therock.example/t.tar.gz",
               "ORCHESTRAI_PLAYBOOK_SHA": "a" * 40, "ORCHESTRAI_REPORTING": "api"}
        def start(cp, bid, *_):
            if bid == "linux/b":
                raise KeyboardInterrupt  # the runner stops the step here
            return "r1"
        with tempfile.NamedTemporaryFile("r") as out:
            with mock.patch.dict(os.environ, {**env, "GITHUB_OUTPUT": out.name}, clear=True), \
                    mock.patch.object(sys, "argv", ["trigger", "--config", CONFIG]), \
                    mock.patch.object(trigger, "start_run", start), \
                    contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(KeyboardInterrupt):
                trigger.main()
            outputs = dict(line.split("=", 1) for line in out.read().splitlines())
        self.assertEqual(json.loads(outputs["run_ids"]), {"linux/a": "r1"})

    def run_status(self, rid, api, wait=0):
        with tempfile.NamedTemporaryFile("r") as out:
            with mock.patch.dict(os.environ, {**CP_ENV, "RUN_ID": rid, "GITHUB_OUTPUT": out.name,
                                              "RUN_STATUS_WAIT_SECONDS": str(wait)}, clear=True), \
                    mock.patch.object(trigger, "api", api), \
                    mock.patch.object(trigger.time, "sleep"), \
                    mock.patch.object(trigger, "control_plane", return_value={}), \
                    contextlib.redirect_stderr(io.StringIO()):
                trigger.run_status_main()
            return out.read()

    def test_run_status_is_read_for_a_retry_and_never_guessed(self):
        self.assertEqual(self.run_status("r1", lambda *a: {"run": {"status": "queued"}}), "status=queued\n")
        self.assertEqual(self.run_status("", lambda *a: self.fail("no run, no call")), "status=never_started\n")

        def down(*a):
            raise ValueError("503")
        self.assertEqual(self.run_status("r1", down), "")  # unknown: the retry is skipped

    def test_run_status_waits_for_a_run_that_is_still_closing(self):
        # It has ended but still reads "running" for a moment.
        api = mock.Mock(side_effect=[{"run": {"status": "running"}}, {"run": {"status": "running"}},
                                     {"run": {"status": "failed"}}])
        self.assertEqual(self.run_status("r1", api, wait=900), "status=failed\n")
        self.assertEqual(api.call_count, 3)

    def test_reportportal_without_its_credential_fails_before_submitting(self):
        with self.assertRaises(SystemExit):
            self.run_main("reportportal", credential="")
        with self.assertRaises(SystemExit):
            self.run_main("both")


class MachinesPerBatch(unittest.TestCase):
    """A batch never asks for more machines than it has playbooks."""

    def run_main(self, mphg, batches):
        env = {**CP_ENV, "BATCHES_JSON": json.dumps(batches), "MACHINES_PER_HW_GROUP": str(mphg),
               "ORCHESTRAI_ROCM_MULTI_ARCH_INDEX_URL": "https://index.example",
               "ORCHESTRAI_THEROCK_URL": "https://therock.example/t.tar.gz",
               "ORCHESTRAI_PLAYBOOK_SHA": "a" * 40, "ORCHESTRAI_REPORTING": "api"}
        start, err = mock.Mock(return_value="r1"), io.StringIO()
        self.wait = mock.Mock()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["trigger", "--config", CONFIG]), \
                mock.patch.object(trigger, "start_run", start), \
                mock.patch.object(trigger, "await_run", self.wait), \
                contextlib.redirect_stderr(err):
            trigger.main()
        requested = {c.args[1]: c.args[2]["run_settings"]["machines_per_hw_group"]
                     for c in start.call_args_list}
        return requested, err.getvalue()

    def test_machines_are_capped_at_the_playbook_count(self):
        one = dict(BATCH, playbooks=["gaia-agents"])
        five = dict(BATCH, playbooks=["gaia-agents", "lemonade-getting-started", "ollama-getting-started", "open-webui-chat", "lmstudio-rocm-llms"])
        requested, log = self.run_main(2, {"linux/one": one, "linux/five": five})
        self.assertEqual(requested, {"linux/one": 1, "linux/five": 2})
        self.assertIn("2 batch(es), 3 machine(s) requested (machines_per_hw_group=2)", log)

    def test_the_default_is_one_machine_per_batch(self):
        requested, log = self.run_main(1, {"linux/stx": BATCH})
        self.assertEqual(requested, {"linux/stx": 1})
        self.assertIn("1 batch(es), 1 machine(s) requested", log)

    def test_the_run_link_opens_its_tests_tab_as_a_page(self):
        # With reporting=api there is no ReportPortal link: the result table
        # links the run, so open it on its tests.
        _, log = self.run_main(1, {"linux/stx": BATCH})
        self.assertIn("/#/runs/r1?tab=tests&presentation=page", log)

    def test_detect_and_trigger_does_not_wait_for_runs(self):
        # Each Test job waits for its own batch (--await-run).
        self.run_main(1, {"linux/stx": BATCH})
        self.wait.assert_not_called()


class AwaitRun(unittest.TestCase):
    """--await-run: one Test job waits for its own batch's run."""

    def run_it(self, run_id, found):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {**CP_ENV, "RUN_ID": run_id, "BATCH_ID": "linux/stx"}), \
                mock.patch.object(trigger, "await_run", return_value=found) as wait, \
                contextlib.redirect_stderr(out):
            return trigger.await_run_main(CONFIG), wait, out.getvalue()

    def test_it_succeeds_once_the_run_has_ended_whatever_its_result(self):
        for status in ("passed", "unstable", "error"):
            rc, wait, _ = self.run_it("r1", {"status": status})
            self.assertEqual(rc, 0, status)
        settings = load_config()["run_settings"]
        # As long as the Control Plane keeps the run queued, then as long as it
        # may execute, each plus the margin.
        self.assertEqual(wait.call_args.args[1:], (
            "linux/stx", "r1", settings["acquire_timeout"] * 60 + trigger.RUN_WAIT_MARGIN,
            settings["max_duration"] * 60 + trigger.RUN_WAIT_MARGIN))

    def test_a_run_that_was_not_seen_to_end_fails_the_step(self):
        self.assertEqual(self.run_it("r1", None)[0], 1)

    def test_a_batch_that_never_started_says_so(self):
        rc, wait, err = self.run_it("", {})
        self.assertEqual(rc, 1)
        wait.assert_not_called()
        self.assertIn("failed to start", err)

    def test_acquire_timeout_is_read_from_the_config_without_yaml(self):
        self.assertEqual(trigger.acquire_timeout_minutes(CONFIG),
                         load_config()["run_settings"]["acquire_timeout"])


class PerBatchWait(unittest.TestCase):
    """Each Test job waits for its own batch, so every batch shows in the graph
    while it runs; the runs that are not pull requests are capped so they leave
    wait runners to pull requests."""

    def test_test_jobs_start_with_detect_and_wait_for_their_own_batch(self):
        for name, first in (("test-playbooks-orchestrai.yml", "detect-and-trigger"),
                            ("orchestrai-pr-command.yml", "command")):
            with open(os.path.join(GITHUB_DIR, "workflows", name)) as f:
                jobs = yaml.safe_load(f)["jobs"]
            self.assertNotIn("await-runs", jobs, name)
            batches = jobs["test-batches"]
            self.assertEqual(batches["needs"], first, name)
            self.assertIn(f"needs.{first}.result == 'success'", batches["if"], name)
            cap = str(batches["strategy"]["max-parallel"])
            # 8 of the 16 wait runners by default: the rest stay free for pull requests.
            self.assertIn("vars.ORCHESTRAI_MAX_PARALLEL_BATCHES || '8'", cap, name)
            waits = [s for s in batches["steps"] if "--await-run" in (s.get("run") or "")]
            self.assertEqual(len(waits), 2 if name.startswith("test-") else 1, name)  # and the retry's
            for key in ("ORCHESTRAI_V2_CI_API_URL", "ORCHESTRAI_V2_OIDC_AUDIENCE",
                        "ORCHESTRAI_V2_PORTAL_URL", "ORCHESTRAI_V2_WORKSPACE"):
                self.assertEqual(batches["env"][key], f"${{{{ vars.{key} }}}}", name)
            for step in waits:
                self.assertEqual(set(step["env"]), {"RUN_ID", "BATCH_ID"}, f"{name}: {step['name']}")
                self.assertEqual(batches["permissions"]["id-token"], "write", name)
        with open(os.path.join(GITHUB_DIR, "workflows", "test-playbooks-orchestrai.yml")) as f:
            cap = yaml.safe_load(f)["jobs"]["test-batches"]["strategy"]["max-parallel"]
        self.assertIn("github.event_name == 'pull_request'", cap)


class WorkflowWiring(unittest.TestCase):
    """Same jobs as before; Detect & Trigger and !orc can request OIDC tokens."""

    def load(self, name):
        with open(os.path.join(GITHUB_DIR, "workflows", name)) as f:
            return yaml.load(f, Loader=yaml.BaseLoader)

    def test_jobs_reporting_input_and_oidc_permission(self):
        wf = self.load("test-playbooks-orchestrai.yml")
        self.assertEqual(list(wf["jobs"]), ["detect-and-trigger", "test-batches",
                                            "cancel-runs", "playbook-results", "test-gate"])
        reporting = wf["on"]["workflow_dispatch"]["inputs"]["reporting"]
        self.assertEqual((reporting["default"], reporting["options"]), ("api", ["api", "reportportal"]))
        self.assertEqual(wf["jobs"]["detect-and-trigger"]["permissions"]["id-token"], "write")
        step = next(s for s in wf["jobs"]["detect-and-trigger"]["steps"] if s.get("id") == "trigger")
        self.assertIn("inputs.reporting", step["env"]["ORCHESTRAI_REPORTING"])
        self.assertEqual(self.load("orchestrai-pr-command.yml")["jobs"]["command"]["permissions"]["id-token"],
                         "write")

    def test_every_job_that_submits_runs_installs_pyyaml_first(self):
        """Each job is a fresh environment: a job that starts runs (the trigger
        without --await-run/--run-status reads the YAML config) must install PyYAML itself.
        The batch job's retry once crashed with No module named 'yaml'."""
        for name in ("test-playbooks-orchestrai.yml", "orchestrai-pr-command.yml"):
            for job_id, job in self.load(name)["jobs"].items():
                steps = job.get("steps") or []
                for i, step in enumerate(steps):
                    run = step.get("run") or ""
                    # --await-run, --run-status and --cancel only call the Control Plane.
                    if ("orchestrai_trigger.py" in run and "--await-run" not in run
                            and "--run-status" not in run and "--cancel" not in run):
                        before = " ".join(s.get("run") or "" for s in steps[:i])
                        self.assertIn("pyyaml", before.lower(), f"{name}:{job_id}: {step.get('name')}")

    def test_the_trigger_fails_without_pyyaml_except_await_run(self):
        """--await-run must keep working where PyYAML is absent."""
        code = ("import sys, builtins; real = builtins.__import__\n"
                "def no_yaml(n, *a, **k):\n"
                "    if n == 'yaml': raise ModuleNotFoundError(\"No module named 'yaml'\")\n"
                "    return real(n, *a, **k)\n"
                "builtins.__import__ = no_yaml\n"
                f"sys.path.insert(0, {SCRIPTS_DIR!r}); import orchestrai_trigger as t\n"
                "print(t.acquire_timeout_minutes(sys.argv[1]), t.max_duration_minutes(sys.argv[1]))")
        import subprocess
        out = subprocess.run([sys.executable, "-c", code, CONFIG], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_every_test_job_waits_for_its_own_batch(self):
        for name, job in (("test-playbooks-orchestrai.yml", "test-batches"),
                          ("orchestrai-pr-command.yml", "test-batches")):
            steps = self.load(name)["jobs"][job]["steps"]
            ids = [s.get("id") for s in steps]
            self.assertNotIn("build", ids, name)
            self.assertIn("--await-run", steps[ids.index("wait")]["run"])
            self.assertEqual(self.load(name)["jobs"][job]["permissions"]["id-token"], "write", name)


class RetryRun(unittest.TestCase):
    def submit(self, retry):
        cp = {"api_url": "https://cp/api/ci/v1", "audience": "a", "portal_url": "https://cp", "workspace": "w"}
        plan = trigger.make_plan(BATCH, "refs/heads/main", load_config(), 1,
                                 "https://github.com/amd/playbooks", "a" * 40, "https://index.example")
        api = mock.Mock(return_value={"run": {"id": "r1"}})
        env = {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1", **({"ORCHESTRAI_RETRY": retry} if retry else {})}
        with mock.patch.object(trigger, "api", api), mock.patch.dict(os.environ, env, clear=True):
            trigger.start_run(cp, "linux/stx", plan, {}, "linux", "", "a" * 40)
        body, key = api.call_args[0][3], api.call_args[0][4]
        return body["plan_document"]["name"], key

    def test_a_retry_is_a_new_run_not_the_original_again(self):
        (name, key), (rname, rkey) = self.submit(""), self.submit("1")
        self.assertNotEqual(key, rkey)  # the idempotency key would return the first run
        self.assertTrue(rname.endswith(" retry 1") and not name.endswith("retry 1"))


class FailureReason(unittest.TestCase):
    def test_a_run_that_ended_says_why_whatever_the_field(self):
        self.assertEqual(trigger.failure_reason({"status": "error", "error": "no machine"}), "error=no machine")
        self.assertEqual(trigger.failure_reason({"status": "error", "outcome": {"failure_reason": "reimage failed"}}),
                         "outcome.failure_reason=reimage failed")
        self.assertEqual(trigger.failure_reason({"status": "error", "id": "r1"}), "")


class AcquireTimeoutValidation(unittest.TestCase):

    def errors_for(self, **run_settings):
        cfg = load_config()
        cfg["run_settings"].update(run_settings)
        return [e for e in trigger.validate_config(cfg, {"b": BATCH}) if "acquire_timeout" in e]

    def test_the_shipped_config_is_valid(self):
        self.assertEqual(self.errors_for(), [])

    def test_non_positive_or_non_integer_values_are_rejected(self):
        for bad in (0, -5, "60", True, 60.5, None):
            self.assertTrue(self.errors_for(acquire_timeout=bad), bad)

    def test_a_wait_longer_than_the_build_limit_is_allowed(self):
        # The Control Plane waits for machines before the build starts, so the
        # wait no longer comes out of max_duration.
        self.assertEqual(self.errors_for(acquire_timeout=360, max_duration=240), [])

    def test_test_jobs_outlast_the_machine_wait_and_the_build(self):
        # One attempt: the wait for its machines (acquire_timeout + margin), then
        # for the run to end (max_duration + margin), plus explicit overhead for
        # late results, checkout, verdicts, upload and summaries.
        import orchestrai_verdict
        settings, margin = load_config()["run_settings"], trigger.RUN_WAIT_MARGIN / 60
        attempt = settings["acquire_timeout"] + margin + settings["max_duration"] + margin
        overhead = 2 * orchestrai_verdict.RESULTS_WAIT_SECONDS / 60 + 30
        workflows = {}
        for name in ("test-playbooks-orchestrai.yml", "orchestrai-pr-command.yml"):
            with open(os.path.join(GITHUB_DIR, "workflows", name)) as f:
                workflows[name] = yaml.safe_load(f)
        orc = workflows["orchestrai-pr-command.yml"]["jobs"]["test-batches"]
        self.assertGreaterEqual(orc["timeout-minutes"], attempt + overhead)
        # The batch job: one attempt, then a retry only while a whole one still fits.
        batch = workflows["test-playbooks-orchestrai.yml"]["jobs"]["test-batches"]
        pick = next(s for s in batch["steps"] if s.get("id") == "pick")
        retry_start = int(pick["env"]["RETRY_START_LIMIT_MINUTES"])
        self.assertGreaterEqual(batch["timeout-minutes"], retry_start + attempt + overhead)
        self.assertLessEqual(batch["timeout-minutes"], 24 * 60)  # the GITHUB_TOKEN's lifetime

    def test_no_overall_limit_means_no_comparison(self):
        self.assertEqual(self.errors_for(acquire_timeout=600, max_duration=0), [])


class SchedulingPolicy(unittest.TestCase):

    def test_fixed_qwen_agent_playbooks_skip_stx_and_pin_krk_to_64gb(self):
        from orchestrai_matrix import build

        cfg = load_config()
        cfg["device_to_tags"] = {
            device: [f"fixture-{device}"] for device in cfg["device_to_gfx"]
        }
        affected = ("github-slack-development-digest", "openhands-getting-started")
        baseline_cfg = load_config()
        baseline_cfg["device_to_tags"] = cfg["device_to_tags"]
        for playbook in affected:
            baseline_cfg["skip_playbook_devices"].pop(playbook, None)

        old_cwd = os.getcwd()
        try:
            os.chdir(os.path.dirname(GITHUB_DIR))
            matrix, batches = build([*affected, "ollama-getting-started"], cfg)
            baseline, _ = build([*affected, "ollama-getting-started"], baseline_cfg)
        finally:
            os.chdir(old_cwd)

        def combinations(entries):
            return {(e["playbook"], e["platform"], e["arch"]) for e in entries}

        excluded = {(pb, os_name, "stx") for pb in affected
                    for os_name in ("linux", "windows")}
        self.assertEqual(combinations(matrix), combinations(baseline) - excluded)
        self.assertTrue(excluded <= combinations(baseline))
        for platform in ("linux", "windows"):
            self.assertEqual(batches[f"{platform}/stx"]["playbooks"],
                             ["ollama-getting-started"])
            # KRK's untagged playbooks run on its 64 GB machine (superset_tags).
            self.assertEqual(batches[f"{platform}/krk+ram_64gb"]["playbooks"],
                             [*affected, "ollama-getting-started"])
            self.assertNotIn(f"{platform}/krk", batches)


class FoldIntoCapacityBatch(unittest.TestCase):
    """A device with a ram_128gb batch runs its untagged playbooks there too."""

    MIXED = ["deepseek-v4-flash-ds4", "lmstudio-rocm-llms", "ollama-getting-started",
             "cvml"]

    def build(self, playbooks=None, **overrides):
        from orchestrai_matrix import build
        cfg = load_config()
        cfg["device_to_tags"] = {device: [f"fixture-{device}"] for device in cfg["device_to_gfx"]}
        cfg.update(overrides)
        old_cwd = os.getcwd()
        try:
            os.chdir(os.path.dirname(GITHUB_DIR))
            return build(playbooks or self.MIXED, cfg, devices={"halo"}, platforms={"linux"})
        finally:
            os.chdir(old_cwd)

    def test_untagged_halo_playbooks_join_the_128gb_batch(self):
        matrix, batches = self.build()
        self.assertEqual(sorted(batches), ["linux/halo+ram_128gb"])
        self.assertEqual(sorted(batches["linux/halo+ram_128gb"]["playbooks"]), sorted(self.MIXED))
        self.assertIn("ram_128gb", batches["linux/halo+ram_128gb"]["tags"])
        # Every Test job waits on the batch its playbook now runs in.
        self.assertEqual({e["batch_id"] for e in matrix}, {"linux/halo+ram_128gb"})

    def test_grgh_runs_the_halo_class_playbooks_untagged(self):
        # grgh's machines (192 GB) carry no ram_* tag: a ram_128gb batch on grgh
        # could never be placed (409 capacity_unsatisfiable), so it gets none.
        from orchestrai_matrix import build
        cfg = load_config()
        cfg["device_to_tags"] = {device: [f"fixture-{device}"] for device in cfg["device_to_gfx"]}
        self.assertNotIn("grgh", cfg["extra_tag_devices"]["ram_128gb"])
        old_cwd = os.getcwd()
        try:
            os.chdir(os.path.dirname(GITHUB_DIR))
            matrix, batches = build(self.MIXED, cfg, devices={"grgh"}, platforms={"linux"})
        finally:
            os.chdir(old_cwd)
        self.assertEqual(sorted(batches), ["linux/grgh"])
        self.assertNotIn("ram_128gb", batches["linux/grgh"]["tags"])
        self.assertIn("lmstudio-rocm-llms", batches["linux/grgh"]["playbooks"])
        self.assertEqual({e["batch_id"] for e in matrix}, {"linux/grgh"})

    def test_without_superset_tags_the_batches_stay_separate(self):
        matrix, batches = self.build(superset_tags=[])
        self.assertEqual(sorted(batches), ["linux/halo", "linux/halo+ram_128gb"])
        self.assertEqual({e["batch_id"] for e in matrix}, set(batches))

    def test_untagged_only_runs_keep_their_own_batch(self):
        _, batches = self.build(["ollama-getting-started", "cvml"])
        self.assertEqual(sorted(batches), ["linux/halo"])

    def test_two_capacity_batches_on_one_device_are_not_guessed_between(self):
        _, batches = self.build(device_extra_tags={
            **load_config()["device_extra_tags"],
            "lmstudio-rocm-llms": {"halo": ["ram_64gb"]}},
            extra_tag_devices={"ram_128gb": ["halo"], "ram_64gb": ["halo"]})
        self.assertEqual(sorted(batches),
                         ["linux/halo", "linux/halo+ram_128gb", "linux/halo+ram_64gb"])

    def test_localized_batches_fold_the_same_way(self):
        from orchestrai_matrix import build
        cfg = load_config()
        cfg["device_to_tags"] = {device: [f"fixture-{device}"] for device in cfg["device_to_gfx"]}
        old_cwd = os.getcwd()
        try:
            os.chdir(os.path.dirname(GITHUB_DIR))
            matrix, batches = build(["lmstudio-rocm-llms", "comfyui-image-gen"], cfg,
                                    devices={"halo"}, platforms={"linux"}, locale="zh-CN")
        finally:
            os.chdir(old_cwd)
        if not batches:
            self.skipTest("no zh-CN playbooks for this selection")
        # One language per run (!orc locale=zh-CN): the batch ID names no locale.
        self.assertEqual(sorted(batches), ["linux/halo+ram_128gb"])
        self.assertEqual({e["batch_id"] for e in matrix}, set(batches))
        self.assertTrue(all(key.startswith("zh-CN/")
                            for key in batches["linux/halo+ram_128gb"]["playbooks"]))


class OpenHandsProvisioning(unittest.TestCase):

    def test_windows_openhands_enables_wsl_without_installer_coordinates(self):
        """The Docker Desktop installer is the dependency's own business: this
        repository neither requires nor forwards its location."""
        cfg = {
            "provisioning": {
                "windows_install_scripts": [],
                "windows_driver": {"source": "driver", "copy": "direct"},
            },
            "extra_install_scripts": load_config()["extra_install_scripts"],
        }
        batch = {
            "platform": "windows",
            "arch": "halo",
            "playbooks": ["openhands-getting-started"],
        }
        builds, missing = trigger.make_builds(batch, cfg)
        self.assertEqual(missing, [])
        self.assertEqual(
            builds["install_scripts"],
            [{
                "script": "InstallationScripts/gfx/windows-wsl.ps1",
                "reboot_after": True,
            }],
        )
        self.assertEqual(builds["vars"], {"driver_source": "driver", "driver_copy": "direct"})

    def test_installer_repository_variables_are_not_read(self):
        cfg = {"pipeline": {}, "provisioning": {}}
        env = {
            "ORCHESTRAI_DOCKER_DESKTOP_INSTALLER_URL": "https://example.invalid/docker.exe",
            "ORCHESTRAI_DOCKER_DESKTOP_INSTALLER_SHA256": "b" * 64,
        }
        with mock.patch.dict(os.environ, env, clear=False):
            trigger.apply_env_overrides(cfg)
        self.assertFalse([k for k in cfg["provisioning"] if "docker" in k])

    def test_linux_openhands_does_not_run_windows_wsl_provisioning(self):
        cfg = {
            "device_families": {"stx": "ryzen_apu"},
            "provisioning": {
                "linux_install_scripts": [],
                "therock_url": "https://example.invalid/therock.tar.gz",
            },
            "extra_install_scripts": load_config()["extra_install_scripts"],
        }
        batch = {
            "platform": "linux",
            "arch": "stx",
            "playbooks": ["openhands-getting-started"],
        }
        builds, missing = trigger.make_builds(batch, cfg)
        self.assertEqual(missing, [])
        self.assertEqual(builds["install_scripts"], [])


class RyzenAINpuXrtProvisioning(unittest.TestCase):
    """The cvml batches need the bundle: a path variable under a secret base."""

    BASE = "https://artifactory.example.invalid/artifactory/REPO"
    PATH = "RyzenAI/1.9.0/drivers/RAI_1.9_Linux_NPU_XRT.zip"

    def build(self, playbooks, env):
        cfg = {
            "device_families": {"stx": "ryzen_apu"},
            "provisioning": {
                "linux_install_scripts": [],
                "therock_url": "https://example.invalid/therock.tar.gz",
            },
            "extra_install_scripts": load_config()["extra_install_scripts"],
        }
        keys = ("ORCHESTRAI_RYZENAI_NPU_XRT_PATH", "ORCHESTRAI_ARTIFACTORY_URL",
                "ORCHESTRAI_RYZENAI_NPU_XRT_URL")
        with mock.patch.dict(os.environ, {k: "" for k in keys}):
            os.environ.update(env)
            trigger.apply_env_overrides(cfg)
        batch = {"platform": "linux", "arch": "stx", "playbooks": playbooks}
        return trigger.make_builds(batch, cfg)

    def test_path_is_joined_to_the_artifactory_base(self):
        builds, missing = self.build(["cvml"], {
            "ORCHESTRAI_RYZENAI_NPU_XRT_PATH": "/" + self.PATH,
            "ORCHESTRAI_ARTIFACTORY_URL": self.BASE + "/",
        })
        self.assertEqual(missing, [])
        self.assertEqual(builds["vars"]["RAI_NPU_XRT_URL"], f"{self.BASE}/{self.PATH}")
        self.assertIn("InstallationScripts/ryzenai/linux-npu-xrt.sh",
                      [s["script"] for s in builds["install_scripts"]])

    def test_path_wins_over_the_full_url_secret(self):
        builds, missing = self.build(["cvml"], {
            "ORCHESTRAI_RYZENAI_NPU_XRT_PATH": self.PATH,
            "ORCHESTRAI_ARTIFACTORY_URL": self.BASE,
            "ORCHESTRAI_RYZENAI_NPU_XRT_URL": "https://old.example.invalid/RAI_1.7.1.zip",
        })
        self.assertEqual(missing, [])
        self.assertEqual(builds["vars"]["RAI_NPU_XRT_URL"], f"{self.BASE}/{self.PATH}")

    def test_path_without_base_is_missing_the_base(self):
        builds, missing = self.build(["cvml"], {"ORCHESTRAI_RYZENAI_NPU_XRT_PATH": self.PATH})
        self.assertEqual(missing, ["ORCHESTRAI_ARTIFACTORY_URL"])
        self.assertNotIn("RAI_NPU_XRT_URL", builds["vars"])

    def test_full_url_in_the_path_variable_is_refused(self):
        for path in (f"{self.BASE}/{self.PATH}", "RyzenAI/../secret.zip", "RyzenAI/1.9 .zip"):
            with self.subTest(path=path):
                builds, missing = self.build(["cvml"], {
                    "ORCHESTRAI_RYZENAI_NPU_XRT_PATH": path,
                    "ORCHESTRAI_ARTIFACTORY_URL": self.BASE,
                })
                self.assertEqual(len(missing), 1)
                self.assertTrue(missing[0].startswith("ORCHESTRAI_RYZENAI_NPU_XRT_PATH (must be"))
                self.assertNotIn("RAI_NPU_XRT_URL", builds["vars"])

    def test_full_url_secret_is_still_read_without_a_path(self):
        builds, missing = self.build(["cvml"], {
            "ORCHESTRAI_RYZENAI_NPU_XRT_URL": "https://old.example.invalid/RAI_1.9.zip",
        })
        self.assertEqual(missing, [])
        self.assertEqual(builds["vars"]["RAI_NPU_XRT_URL"], "https://old.example.invalid/RAI_1.9.zip")

    def test_cvml_without_any_bundle_is_missing_the_path(self):
        builds, missing = self.build(["cvml"], {})
        self.assertEqual(missing, ["ORCHESTRAI_RYZENAI_NPU_XRT_PATH"])

    def test_other_batches_need_no_bundle(self):
        builds, missing = self.build(["openhands-getting-started"], {})
        self.assertEqual(missing, [])
        self.assertNotIn("RAI_NPU_XRT_URL", builds["vars"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
