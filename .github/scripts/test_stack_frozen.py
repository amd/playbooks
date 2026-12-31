# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import stack_frozen as frozen
import stack_pilot as pilot


class Frozen(unittest.TestCase):
    def test_complete_scope_and_changed_group(self):
        current = frozen.plan("current")
        candidate = frozen.plan("candidate")
        self.assertEqual(len(current["targets"]), 6)
        self.assertEqual(len(candidate["targets"]), 4)
        for item in current["targets"]:
            book, system = item["book"], item["os"]
            _, control = frozen.select(book, system, "current")
            self.assertEqual(item["lock"], pilot.digest(control["wheels"]))
            self.assertTrue(all("stack_frozen.py install" in s for s in item["commands"]))
            if item["profile"] == "unsloth":
                with self.assertRaises(ValueError):
                    frozen.select(book, system, "candidate")
                continue
            _, update = frozen.select(book, system, "candidate")
            self.assertNotEqual(control["digest"], update["digest"])
            delta = {
                k
                for k in set(control["wheels"]) | set(update["wheels"])
                if control["wheels"].get(k) != update["wheels"].get(k)
            }
            self.assertTrue(delta and delta <= set(pilot.AMD_WHEELS))

    @patch("platform.system", return_value="Linux")
    @patch("platform.machine", return_value="x86_64")
    def test_linux_bootstrap_fails_closed_before_extraction(self, machine, system):
        data, lock = frozen.select(pilot.BOOKS[0], "linux", "current")
        self.assertEqual(lock["python"], frozen.LINUX_PYTHON)
        with tempfile.TemporaryDirectory() as tmp, patch("urllib.request.urlopen") as fetch:
            root = Path(tmp) / "cpython"
            with self.assertRaisesRegex(ValueError, "No pinned Linux interpreter"):
                frozen.create_linux_venv(data, {**lock, "python": "3.12.3"}, root)
            fetch.assert_not_called()
            fetch.return_value = io.BytesIO(b"wrong archive")
            with self.assertRaisesRegex(ValueError, "Package source changed"):
                frozen.create_linux_venv(data, lock, root)
            fetch.assert_called_once_with(frozen.LINUX_URL, timeout=90)
            self.assertFalse((root / "bin").exists())

    def test_partial_wrong_and_unrelated_inventory(self):
        _, lock = frozen.select(pilot.BOOKS[0], "linux", "current")
        runtime = {
            "abi": "cpython-312",
            "python": lock["python"],
            "os": lock["os"],
            "packages": {**{k: v[0] for k, v in lock["wheels"].items()}, "pip": lock["pip"]},
            "git": {},
        }
        hashes = {k: v[1] for k, v in lock["wheels"].items()}
        self.assertTrue(frozen.matches(lock, runtime, hashes))
        self.assertFalse(frozen.matches(lock, runtime, {**hashes, "filelock": "b" * 64}))
        self.assertFalse(frozen.matches(lock, {**runtime, "python": "3.12.0"}, hashes))
        runtime["packages"]["foreign"] = "0"
        self.assertFalse(frozen.matches(lock, runtime, hashes))

    def test_modified_hash_or_mislabelled_lock_cannot_be_loaded(self):
        for field in ("intent", "status", "digest", "extra"):
            doc = frozen.read(frozen.LOCK)
            os = doc["systems"]["linux"]
            if field == "digest":
                os["base"]["current"]["torch"][1] = "0" * 64
            elif field == "extra":
                os["extras"][pilot.BOOKS[0]]["torch"] = os["base"]["current"]["torch"]
            else:
                doc[field] = "approved"
            with self.assertRaises(ValueError):
                frozen.select(pilot.BOOKS[0], "linux", "current", doc)
