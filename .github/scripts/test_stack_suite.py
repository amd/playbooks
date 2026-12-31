# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import orchestrai_trigger as trigger
import stack_devices as devices
import stack_frozen as frozen
import stack_pilot as pilot
import stack_shared as shared
import stack_suite as suite


class Suite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sha = pilot.git("rev-parse", "HEAD")
        cls.env = {
            "GITHUB_REPOSITORY": pilot.REPO, "GITHUB_REF": "refs/heads/saman/stack-pilot",
            "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_RUN_ID": "42", "GITHUB_SHA": cls.sha, "ORCHESTRAI_PLAYBOOK_SHA": cls.sha,
            "STACK_MODE": "suite", "PILOT_MODE": "suite", "STACK_LAYOUT": "shared",
            "STACK_SET": "current", "MACHINES": "1", "MACHINES_PER_HW_GROUP": "1",
            "PLATFORMS": "all", "DEVICES": "", "LOCALE": "", "PLAYBOOK_INPUT": "",
            "PLAYBOOK_REF_INPUT": cls.sha, "ORCHESTRAI_REPORTING": "api", "REPORTING": "api",
            "WINDOWS_DRIVER": "public", "STACK_BATCH_ID": "windows/krk", "ORCHESTRAI_RETRY": "",
        }

    def test_one_batch_per_slot_and_guarded_inputs(self):
        batches = {"windows/krk": {}, "linux/halo": {}}
        with patch.dict(os.environ, self.env):
            pilot.check_dispatch()
            self.assertEqual(suite.select_batch(batches), {"windows/krk": {}})
            for field, value in [
                ("GITHUB_REF", "refs/heads/main"), ("GITHUB_EVENT_NAME", "pull_request"),
                ("GITHUB_RUN_ATTEMPT", "2"), ("STACK_SET", "candidate"), ("STACK_LAYOUT", "clean"),
            ]:
                with patch.dict(os.environ, {field: value}):
                    with self.assertRaises(ValueError):
                        pilot.check_dispatch()
                    with self.assertRaises(ValueError):
                        suite.select_batch(batches)
            for field, value in [
                ("DEVICES", "halo"), ("PLAYBOOK_REF_INPUT", "main"), ("MACHINES", "2"),
                ("LOCALE", "all"), ("WINDOWS_DRIVER", "internal"), ("REPORTING", "reportportal"),
            ]:
                with patch.dict(os.environ, {field: value}), self.assertRaises(ValueError):
                    pilot.check_dispatch()

    def test_mixed_batch_routes_only_the_two_consumers(self):
        batch = {
            "arch": "krk", "platform": "windows", "tags": ["test"],
            "playbooks": [*pilot.BOOKS, "cvml"],
        }
        config = {
            "test_path_template": "test/{platform}",
            "run_settings": {"max_duration": 10, "max_test_case_duration": 5, "acquire_timeout": 2},
        }
        ref = self.env["GITHUB_REF"]
        with patch.dict(os.environ, self.env):
            plan = trigger.make_plan(batch, ref, config, 1, pilot.SOURCE, self.sha, "test")
            marks = [g["variables"]["PLAYBOOK_REF"] for g in plan["groups"]]
            self.assertEqual(marks, [pilot.dispatch_id()] * 2 + [ref, ref])
            self.assertEqual(plan["run_settings"]["machines_per_hw_group"], 1)
            self.assertTrue(all(g["variables"]["PLAYBOOK_SHA"] == self.sha for g in plan["groups"]))

    def test_each_device_has_exact_verified_base_membership(self):
        keys = set()
        for device, gfx in pilot.TARGETS.items():
            for system in pilot.PLATFORMS:
                pair = []
                for book in suite.PAIR:
                    data, lock = frozen.select(book, system, "current", device=device)
                    self.assertEqual((data["device"], data["gfx"]), (device, gfx))
                    self.assertEqual(
                        {n for n in lock["base"] if "-device-" in n}, set(devices.device_wheels(gfx))
                    )
                    pair.append(shared.base_key(lock))
                self.assertEqual(pair[0], pair[1])
                self.assertNotIn(pair[0], keys)
                keys.add(pair[0])
        self.assertEqual(len(keys), 14)
        for device, book, lane in [("stx", pilot.BOOKS[2], "current"), ("krk", pilot.BOOKS[0], "candidate"),
                                   ("unknown", pilot.BOOKS[0], "current")]:
            with self.assertRaises(ValueError):
                frozen.select(book, "linux", lane, device=device)
        doc = frozen.read(devices.LOCK)
        doc["systems"]["linux"]["gfx1100"]["wheels"]["rocm"][1] = "a" * 64
        with tempfile.TemporaryDirectory() as tmp, patch.object(devices, "LOCK", Path(tmp) / "pins.json"):
            devices.LOCK.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                frozen.select(suite.PAIR[0], "linux", "current", device="rx7900xt")

    def test_missing_or_duplicate_batch_cannot_pass(self):
        batches = [
            {"arch": d, "platform": s, "playbooks": list(suite.PAIR)}
            for d in pilot.TARGETS for s in pilot.PLATFORMS
        ]
        batches.append({"arch": "halo_box", "platform": "windows", "playbooks": ["zenith-getting-started"]})
        with patch.dict(os.environ, self.env), tempfile.TemporaryDirectory() as tmp:
            doc = suite.report(batches, Path(tmp))
            self.assertEqual(len(doc["entries"]), 29)
            self.assertTrue(all(e["outcome"] == "MISSING" for e in doc["entries"]))
            self.assertFalse(doc["promoted"])
            for bad in [batches[:-1], batches + batches[:1], copy.deepcopy(batches)]:
                if len(bad) == len(batches):
                    bad[0]["playbooks"].pop()
                with self.assertRaises(ValueError):
                    suite.index(bad)
