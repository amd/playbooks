# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest.mock import patch

import stack_pilot as pilot


class Plans(unittest.TestCase):
    def test_cross_product(self):
        plan = pilot.plan()
        self.assertEqual(
            {(t["book"], t["os"]) for t in plan["targets"]},
            {(b, s) for b in pilot.BOOKS for s in pilot.PLATFORMS},
        )
        self.assertEqual(len(plan["targets"]), 6)
        for t in plan["targets"]:
            self.assertGreater(len(t["steps"]), 3)
            base, extras = t["commands"]
            self.assertIn("device-gfx1151", base)
            if t["profile"] == "unsloth":
                self.assertRegex(extras, r"unsloth.git@[0-9a-f]{40}")
                self.assertIn("rocm7.14", base)
            else:
                self.assertLess(base.index("fsspec=="), base.index("torch["))
                self.assertIn("rocm10.2", base)
                self.assertIn("rocm-10.2.0-py3-none-any.whl", base)
                self.assertIn("stack_build.py", base)
                import run_playbook_tests as runner

                path = (
                    runner.find_playbook_path(t["book"])
                    / "assets"
                    / "../../../../.github/scripts/stack_build.py"
                )
                self.assertEqual(path.resolve(), pilot.ROOT / ".github/scripts/stack_build.py")
            if t["book"] == "pytorch-finetuning":
                self.assertEqual("bitsandbytes" in extras, t["os"] == "linux")

    def test_wrong_source_or_ambiguous_selector(self):
        env = {
            "GITHUB_REPOSITORY": pilot.REPO,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_SHA": pilot.git("rev-parse", "HEAD"),
            "PILOT_MODE": "record",
            "PLAYBOOK_INPUT": pilot.BOOKS[0],
            "DEVICES": "halo",
            "PLATFORMS": "linux",
        }
        with patch.dict(os.environ, {**env, "MACHINES": "1", "LOCALE": "", "PLAYBOOK_REF_INPUT": "main"}):
            pilot.check_dispatch()
            for k, v in [
                ("GITHUB_REPOSITORY", "example/playbooks"),
                ("DEVICES", "halo_box"),
                ("GITHUB_SHA", "main"),
                ("PLAYBOOK_REF_INPUT", "another-branch"),
                ("PLAYBOOK_INPUT", ""),
                ("PLATFORMS", "all"),
                ("MACHINES", "2"),
                ("LOCALE", "zh-CN"),
            ]:
                with self.subTest(k=k), patch.dict(os.environ, {k: v}), self.assertRaises(ValueError):
                    pilot.check_dispatch()

    def test_mixed_builds_and_git_heads_rejected(self):
        data = pilot.intent()
        data["profiles"]["shared"]["torch"] = "2.14.0+rocm10.0.0"
        with self.assertRaises(ValueError):
            pilot.commands(data, pilot.BOOKS[0], "linux")
        data["playbooks"][pilot.BOOKS[2]]["packages"] = [
            "unsloth @ git+https://github.com/unslothai/unsloth.git"
        ]
        with self.assertRaises(ValueError):
            pilot.commands(data, pilot.BOOKS[2], "linux")
