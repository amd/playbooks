# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Shared Halo installs. Exercise pip offline with small, synthetic wheels."""

import os
import shutil
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest.mock import patch

import stack_frozen as frozen
import stack_pilot as pilot
import stack_replay as replay
import stack_report
import stack_resolve
import stack_shared as shared
from test_stack_replay import sites, wheel


class Shared(unittest.TestCase):
    def test_shared_plan_and_keys(self):
        plan = frozen.plan("current", "shared")
        self.assertEqual([(t["book"], t["os"]) for t in plan["targets"]], [(b, "linux") for b in pilot.BOOKS[:2]])
        keys = set()
        for target in plan["targets"]:
            book = target["book"]
            _, lock = frozen.select(book, "linux", "current")
            keys.add(shared.base_key(lock))
            self.assertTrue(all("--shared" in command for command in target["commands"]))
            _, candidate = frozen.select(book, "linux", "candidate")
            self.assertNotEqual(shared.base_key(candidate), shared.base_key(lock))
            changed = {**lock["wheels"], "transformers": ["9.9", "f" * 64]}
            self.assertEqual(shared.base_key({**lock, "wheels": changed}), shared.base_key(lock))
        self.assertEqual(len(keys), 1)
        for book, system in [(pilot.BOOKS[2], "linux"), (pilot.BOOKS[0], "windows")]:
            with self.assertRaises(ValueError):
                shared.base_key(frozen.select(book, system, "current")[1])

    def test_only_trusted_manual_linux(self):
        env = {
            "GITHUB_REPOSITORY": pilot.REPO, "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/saman/stack-pilot", "GITHUB_SHA": pilot.git("rev-parse", "HEAD"),
            "GITHUB_RUN_ID": "101", "GITHUB_RUN_ATTEMPT": "1",
            "STACK_LAYOUT": "shared", "STACK_SET": "current", "PILOT_MODE": "record",
            "PLAYBOOK_INPUT": ",".join(pilot.BOOKS[:2]), "DEVICES": "halo",
            "PLATFORMS": "linux", "LOCALE": "", "MACHINES": "1", "PLAYBOOK_REF_INPUT": "main",
        }
        with patch.dict(os.environ, env):
            pilot.check_dispatch()
            self.assertEqual(pilot.dispatch_id(), "stack-pilot/record/101/1/shared/current")
            for key, value in [
                ("GITHUB_REF", "refs/heads/main"), ("GITHUB_EVENT_NAME", "pull_request"),
                ("PLAYBOOK_INPUT", pilot.BOOKS[2]), ("PLATFORMS", "windows"), ("MACHINES", "2"),
                ("PILOT_MODE", "replay"),
            ]:
                with patch.dict(os.environ, {key: value}), self.assertRaises(ValueError):
                    pilot.check_dispatch()

    @unittest.skipUnless(sys.platform == "linux", "Linux filesystem locks and permissions")
    def test_two_app_venvs_one_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(shared, "cache_root", return_value=root):
                try:
                    self.exercise(root)
                finally:
                    for path in root.rglob("*"):
                        if path.is_dir() and not path.is_symlink():
                            path.chmod(0o700)

    def exercise(self, root):
        def build(data, lock, house):
            self.assertEqual(set(lock["wheels"]), set(pilot.AMD))
            for name in lock["wheels"]:
                shutil.copy(next(fixture.glob(f"{name}-*.whl")), house)

        def download(pins, house):
            self.assertEqual(list(pins), [app])
            shutil.copy(next(fixture.glob(f"{app}-*.whl")), house)
            return {app: lock["wheels"][app]}

        # Reuse real wheel bytes since building at a later time changes the ZIP timestamp.
        fixture = root / "fixture"
        fixture.mkdir()
        common = {name: wheel(fixture, name, "1") for name in pilot.AMD}
        proofs = []
        with patch.object(frozen, "prepare", side_effect=build) as prepare, patch.object(
            stack_resolve, "download", side_effect=download
        ):
            for i, book in enumerate(pilot.BOOKS[:2]):
                app = f"app{i}"
                env = root / book
                venv.create(env, with_pip=True)
                pip = replay.run(env, "-c", "import pip;print(pip.__version__)").decode().strip()
                lock = {
                    "os": "linux", "book": book, "python": sys.version.split()[0], "pip": pip,
                    "wheels": {**common, app: wheel(fixture, app, "1", "torch==1")}, "base": sorted(common),
                }
                report = env / "base.json"
                shared.install(env, {}, lock, "base", env / "house", report)
                shared.install(env, {}, lock, "extras", env / "house", env / "extra.json")
                base, hashes, proof = shared.finish(env, lock, report, lambda *args: replay.run(env, *args))
                self.assertEqual(hashes, {n: v[1] for n, v in common.items()})
                self.assertFalse((sites(env) / "torch").exists())
                self.assertTrue((sites(env) / app).is_dir())
                self.assertFalse((base / app).exists())
                self.assertIn(str(base), replay.run(env, "-c", "import torch;print(torch.__file__)").decode())
                proofs.append(proof)
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual([p["action"] for p in proofs], ["installed", "reused"])
        self.assertTrue(stack_report.confirmed_reuse(proofs, 2, {"run"}))
        self.assertFalse(stack_report.confirmed_reuse(proofs, 2, {"run", "other"}))
        for field in ("action", "instance", "app", "content"):
            bad = {**proofs[1], field: "installed" if field == "action" else "b" * 32}
            if field == "app":
                bad[field] = proofs[0]["app"]
            self.assertFalse(stack_report.confirmed_reuse([proofs[0], bad], 2, {"run"}))
        module = base / "torch/__init__.py"
        module.chmod(0o600)
        module.write_text("changed")
        module.chmod(0o400)
        with self.assertRaisesRegex(ValueError, "files changed"):
            shared.publish(root, env, {}, lock)
