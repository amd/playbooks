# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import stack_compat as compat
import stack_install
import stack_pilot as pilot
import stack_resolve as resolver
from test_stack_replay import wheel


class Resolution(unittest.TestCase):
    def test_compatibility_is_never_a_gpu_pass(self):
        plan = pilot.plan()
        data = pilot.intent()
        preview = {
            "source": plan["commit"],
            "shared": data["profiles"]["shared"],
            "abi": "cp312",
            "current": plan["intent"],
            "proposed": plan["intent"],
        }
        current, isolated = [], []
        for system in pilot.PLATFORMS:
            header = {
                "commit": plan["commit"],
                "device_target": "gfx1151",
                "promoted": False,
                "gpu_tested": False,
                "python": "3.12.16",
                "os": system,
            }
            rows = {}
            current.append({**header, "trials": {"current": rows}})
            for t in (t for t in plan["targets"] if t["os"] == system):
                profile = data["profiles"][t["profile"]]
                legacy = t["profile"] == "unsloth"
                version = profile["torch"].split("+rocm")[-1]
                versions = {k: profile[k] for k in pilot.AMD}
                versions.update({k: version for k in ("rocm", *pilot.SDK_WHEELS)})
                devices = {
                    k.replace("gfx115x", "gfx11") if legacy else k: profile[v]
                    for k, v in pilot.DEVICE_WHEELS.items()
                }
                versions.update(devices)
                versions["transformers"] = "5.10.1"
                if legacy:
                    versions.update({"rocm-bootstrap": "0.1.0", "unsloth": "1", "unsloth-zoo": "1"})
                wheels = {k: [v, "a" * 64] for k, v in versions.items()}
                clean = {"inventory": "matched", "pip_check": True, "inherited": 0, "cpu_tensor": True}
                row = {
                    "inputs": t["inputs"],
                    "wheels": wheels,
                    "digest": pilot.digest(wheels),
                    "clean": clean,
                }
                if legacy:
                    rev = data["playbooks"][t["book"]]["packages"][0].split("@")[-1]
                    isolated.append({**header, **row, "book": t["book"], "git": rev})
                else:
                    rows[t["book"]] = {
                        **row,
                        "shared": {**clean, "inherited": len(wheels) - 1},
                        "base_digest": "b" * 64,
                        "base_bytes": 123,
                    }
        report = compat.summarize(preview, current, isolated)
        self.assertIsNone(report["known_good"])
        self.assertFalse(report["promoted"])
        self.assertEqual(len(report["entries"]), 6)
        self.assertTrue(all(t["gpu"] == "untested" for t in report["entries"]))
        for missing, exceptions in ((current[:1], isolated), (current, isolated[:1]), (current, current)):
            with self.assertRaises((KeyError, ValueError)):
                compat.summarize(preview, missing, exceptions)
        isolated[0]["git"] = "b" * 40
        with self.assertRaises(ValueError):
            compat.summarize(preview, current, isolated)

    def test_exact_local_build_binding_and_no_urls(self):
        local = {"rocm @ file:///this/build.whl": ("rocm", "10.2.0")}
        result = resolver.parse_versions("rocm @ file:///this/build.whl\ntorch==2.15.0+rocm10.2.0", local)
        self.assertEqual(result, {"rocm": "10.2.0", "torch": "2.15.0+rocm10.2.0"})
        for line in (
            "rocm @ file:///other/build.whl",
            "torch @ https://example.invalid/a.whl",
            "torch>=1",
            "pip==23",
            "torch==1\ntorch==2",
            "nvidia-cuda==2",
        ):
            with self.assertRaises(ValueError):
                resolver.parse_versions(line, local)

    def test_control_holds_application_dependencies(self):
        data = pilot.intent()
        base = {"rocm": "10.2.0", **{k: data["profiles"]["shared"][k] for k in pilot.AMD}}
        default = {**base, "trl": "1"}
        control = {"base": base, "consumers": dict.fromkeys(resolver.BOOKS, default)}
        for consumer in ({**default, "trl": "2"}, {**default, "torch": "2"}, {**default, "other": "1"}):
            with (
                patch.object(resolver, "resolve", side_effect=[base, consumer]),
                self.assertRaises(ValueError),
            ):
                resolver.group(data, "linux", Path(__file__), control)

    def test_wheel_hashes_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            expected = wheel(root, "local-test", "1")
            pins = {"local-test": "1"}
            self.assertEqual(resolver.download(pins, root, built=("local-test",)), {"local-test": expected})
            path = next(root.glob("*.whl"))
            path.rename(root / path.name.replace("-1-", "-2-"))
            with self.assertRaises(ValueError):
                resolver.download({"local-test": "2"}, root, built=("local-test",))
            with self.assertRaises(ValueError):
                resolver.download(pins, root, built=("local-test",))

    def test_check_shared_data_before_use(self):
        pins = {"base": ["1", "a" * 64], "app": ["2", "a" * 64]}
        previous = {resolver.BOOKS[0]: {"wheels": pins}}
        changed = {**pins, "app": ["2", "b" * 64]}
        with (
            patch.object(resolver, "download", return_value=changed),
            patch.object(stack_install, "trial") as trial,
        ):
            with self.assertRaises(ValueError):
                stack_install.exercise(
                    None, None, {"base": {}, "consumers": {resolver.BOOKS[0]: {}}}, {}, previous
                )
            trial.assert_not_called()
