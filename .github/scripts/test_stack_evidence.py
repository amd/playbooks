# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest.mock import patch

import orchestrai_trigger as trigger
import run_playbook_tests as runner
import stack_evidence as evidence
import stack_frozen as frozen
import stack_pilot as pilot
import stack_policy as policy
import stack_replay
import stack_report
import stack_runtime as runtime


class PilotEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = pilot.plan()
        cls.target = cls.plan["targets"][0]
        cls.dispatch = "stack-pilot/record/123/1"

    def setUp(self):
        profile = pilot.intent()["profiles"]["shared"]
        self.record = {
            "schema": 1,
            "commit": self.plan["commit"],
            "intent": self.plan["intent"],
            "inputs": self.target["inputs"],
            "os": "linux",
            "device": "halo",
            "book": pilot.BOOKS[0],
            "dispatch": self.dispatch,
            "locale": "",
            "wheels": {
                k: "a" * 64
                for k in (
                    *pilot.AMD,
                    *pilot.DEVICE_WHEELS,
                    "rocm",
                    "rocm-sdk-core",
                    "rocm-sdk-libraries",
                    "rocm-sdk-device-gfx1151",
                )
            },
            "steps": [[s, "pass"] for s in self.target["steps"]],
            "runtime": {
                "abi": "cpython-312",
                "python": "3.12.1",
                "kernel": "6.8",
                "os": "linux",
                "gfx": "gfx1151",
                "hip": "10.2.0",
                "driver": "amdgpu-6.8",
                "duplicates": [],
                "venv": True,
                "gpu_ok": True,
                "consistent": True,
                "git": {},
                "packages": {
                    **{k: profile[k] for k in pilot.AMD},
                    **{k: profile[name] for k, name in pilot.DEVICE_WHEELS.items()},
                    "transformers": "5.10.1",
                    "safetensors": "0.6.2",
                    "accelerate": "1.0",
                    **{
                        k: "10.2.0"
                        for k in ("rocm", "rocm-sdk-core", "rocm-sdk-libraries", "rocm-sdk-device-gfx1151")
                    },
                    "sentencepiece": "1.0",
                    "protobuf": "1.0",
                    "fsspec": "2025.9.0",
                },
            },
        }
        self.test = {
            "group": "playbook-" + pilot.BOOKS[0],
            "job_id": "j1",
            "execution_id": "e1",
            "flaky": False,
            "attempt": 1,
            "outcome": "passed",
        }

    def collect(self, record, **changes):
        log = {
            "run_id": "r1",
            "job_id": "j1",
            "stream": "stdout",
            "log": "noise\n" + "\n".join(evidence.frames(record)),
        }
        with (
            patch.object(trigger, "control_plane", return_value={}),
            patch.object(trigger, "api", return_value=log),
        ):
            return evidence.collect("r1", {**self.test, **changes}, self.plan, self.target, self.dispatch)

    def test_partial_retry_and_foreign_evidence(self):
        self.assertTrue(self.collect(self.record)["verified"])
        for k, v in (("flaky", True), ("outcome", "failed"), ("outcome", "skipped")):
            self.assertFalse(self.collect(self.record, **{k: v})["verified"])
        for k, v in (
            ("inputs", "stale"),
            ("commit", "other"),
            ("dispatch", "other"),
            ("steps", []),
            ("device", "halo_box"),
            ("locale", "zh-CN"),
        ):
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.collect({**self.record, k: v})
        with self.assertRaises(ValueError):
            self.collect(self.record, job_id="j2")
        self.record["steps"][-1][1] = "skip"
        self.assertFalse(self.collect(self.record)["verified"])

    def test_shared_gate_demands_four_exact_clean_replays(self):
        proposed, trials, dispatches = {}, {}, {}
        plan = frozen.plan("candidate")
        dispatch = self.dispatch + "/candidate"
        for i, target in enumerate(plan["targets"]):
            if target["profile"] != "shared":
                continue
            key = policy.key(target)
            record = copy.deepcopy(self.record)
            record.update(
                book=target["book"],
                os=target["os"],
                inputs=target["inputs"],
                steps=[[name, "pass"] for name in target["steps"]],
            )
            runtime_data = record["runtime"]
            runtime_data["os"] = target["os"]
            _, pin = frozen.select(target["book"], target["os"], "candidate")
            runtime_data["python"] = pin["python"]
            runtime_data["packages"] = {**{k: v[0] for k, v in pin["wheels"].items()}, "pip": pin["pip"]}
            record.update(lock=pin["digest"], dispatch=dispatch, intent=plan["intent"])
            record["wheels"] = {k: v[1] for k, v in pin["wheels"].items()}
            bom = {
                **record,
                "run_id": "r1",
                "execution_id": f"e{i}",
                "attempt": 1,
                "native_pass": True,
                "flaky": False,
            }
            lock = stack_replay.draft(bom, plan, dispatch)
            proposed[key] = lock
            dispatches[key] = dispatch
            trials[key] = {
                "bom": bom,
                "replay": {
                    "draft": lock,
                    "digest": pilot.digest(lock),
                    "replayed": copy.deepcopy(runtime_data),
                },
            }

        def check():
            return policy.check_shared(plan, proposed, trials, dispatches)

        self.assertEqual(check(), {"coverage": "complete", "promoted": False})
        prior = trials.pop(key)
        with self.assertRaises(ValueError):
            check()
        trials[key] = prior
        trials[key]["replay"]["replayed"]["packages"]["torch"] = "2.99"
        with self.assertRaises(ValueError):
            check()
        trials[key]["replay"]["replayed"] = trials[key]["bom"]["runtime"]
        trials[key]["bom"]["wheels"]["torch"] = "c" * 64
        with self.assertRaises(ValueError):
            check()
        # A different torch hash for the second consumer is invalid even if its own replay agrees.
        changed = copy.deepcopy(proposed[key])
        changed["wheels"]["torch"][1] = "c" * 64
        proposed[key] = changed
        trials[key]["replay"].update(draft=changed, digest=pilot.digest(changed))
        with self.assertRaises(ValueError):
            check()

    def test_only_complete_first_pass_wheels_can_be_replayed(self):
        row = self.collect(self.record)
        with self.assertRaises(ValueError):
            stack_replay.draft(row, self.plan, self.dispatch)
        row["wheels"] = {k: "a" * 64 for k in row["runtime"]["packages"]}
        draft = stack_replay.draft(row, self.plan, self.dispatch)
        self.assertEqual(draft["wheels"]["torch"], [row["runtime"]["packages"]["torch"], "a" * 64])
        for mark in ({"native_pass": False}, {"flaky": True}, {"attempt": 2}, {"execution_id": ""}):
            with self.assertRaises(ValueError):
                stack_replay.draft({**row, **mark}, self.plan, self.dispatch)
        row["runtime"]["git"]["accelerate"] = "a" * 40
        with self.assertRaises(ValueError):
            stack_replay.draft(row, self.plan, self.dispatch)

    def test_wrong_or_unhashed_device_package_is_not_verified(self):
        name = "amd-torch-device-gfx1151"
        del self.record["wheels"][name]
        self.assertFalse(self.collect(self.record)["verified"])
        self.record["wheels"][name] = "a" * 64
        self.record["runtime"]["packages"][name] = "2.15.0+rocm10.2.0"
        self.assertFalse(self.collect(self.record)["verified"])

    def test_all_direct_dependencies_are_present(self):
        del self.record["runtime"]["packages"]["accelerate"]
        self.assertFalse(self.collect(self.record)["verified"])

    def test_wrong_hip_and_duplicate(self):
        for k, v in (
            ("gfx", "gfx1100"),
            ("hip", ""),
            ("duplicates", ["torch"]),
            ("gpu_ok", False),
            ("consistent", False),
            ("venv", False),
        ):
            r = copy.deepcopy(self.record)
            r["runtime"][k] = v
            self.assertFalse(self.collect(r)["verified"])

    def test_invalid_frames_and_no_private_fields(self):
        self.record["runtime"]["url"] = "https://private.invalid"
        self.record["unexpected"] = "private"
        self.assertNotIn("private", json.dumps(self.collect(self.record)))
        frame = evidence.frames(self.record)[0]
        for bad in ("", frame + "\n" + frame, frame[:-4], frame.replace("0/1", "1/1")):
            with self.assertRaises((ValueError, evidence.zlib.error)):
                evidence.decode(bad)
        with self.assertRaises(ValueError):
            evidence.project({**self.record["runtime"], "driver": "C:/private/file"})

    def test_downloaded_batch_requires_complete_first_pass(self):
        book = pilot.BOOKS[0]
        row = {
            "arch": "halo",
            "platform": "linux",
            "playbook": book,
            "stack_verified": True,
            "outcome": "PASSED",
            "flaky": False,
            "attempt": 1,
        }
        raw = self.collect(self.record)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / book).mkdir()
            batch = root / "batch.json"
            bom = root / book / "bom.json"

            def run(rows):
                batch.write_text(json.dumps(rows))
                result = stack_report.report(self.plan, [book], "linux", self.dispatch, root)
                self.assertFalse(result["promoted"])
                return result["entries"][0]["status"]

            self.assertEqual(run([row]), "unverified")
            bom.write_text(json.dumps(raw))
            self.assertEqual(run([row]), "observed_pass")
            for changes in (
                {"flaky": True},
                {"attempt": 2},
                {"stack_verified": False},
                {"outcome": "FAILED"},
            ):
                self.assertEqual(run([{**row, **changes}]), "unverified")
            self.assertEqual(run([]), "unverified")
            batch.unlink()
            result = stack_report.report(self.plan, [book], "linux", self.dispatch, root)
            self.assertEqual(result["entries"][0]["reason"], "missing_result")
            for rows in ([row, row], [{**row, "arch": "halo_box"}], [{**row, "covered_by": book}]):
                with self.assertRaises(ValueError):
                    run(rows)
            bom.write_text(json.dumps({**raw, "dispatch": "old"}))
            with self.assertRaises(ValueError):
                run([row])

    def test_paired_gpu_observations_need_shared_install_evidence(self):
        import stack_shared

        plan = frozen.plan("current", "shared")
        dispatch = self.dispatch + "/shared/current"
        books = list(pilot.BOOKS[:2])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = []
            for i, target in enumerate(t for t in plan["targets"] if t["os"] == "linux"):
                book = target["book"]
                _, lock = frozen.select(book, "linux", "current")
                record = copy.deepcopy(self.record)
                record.update(
                    book=book, inputs=target["inputs"], dispatch=dispatch, lock=lock["digest"],
                    steps=[[name, "pass"] for name in target["steps"]],
                    wheels={k: v[1] for k, v in lock["wheels"].items()},
                    run_id="run", execution_id=f"e{i}", attempt=1, native_pass=True, flaky=False,
                    shared={
                        "key": stack_shared.base_key(lock), "instance": "a" * 32, "content": "b" * 64,
                        "app": str(i) * 32, "inherited": len(lock["base"]),
                        "action": "installed" if i == 0 else "reused",
                    },
                )
                record["runtime"].update(
                    python=lock["python"],
                    packages={**{k: v[0] for k, v in lock["wheels"].items()}, "pip": lock["pip"]},
                )
                folder = root / book
                folder.mkdir()
                (folder / "bom.json").write_text(json.dumps(record))
                rows.append({
                    "playbook": book, "arch": "halo", "platform": "linux", "outcome": "PASSED",
                    "stack_verified": True, "attempt": 1, "flaky": False,
                })
            (root / "batch.json").write_text(json.dumps(rows))

            def statuses():
                result = stack_report.report(plan, books, "linux", dispatch, root)
                self.assertFalse(result["promoted"])
                return [r["status"] for r in result["entries"]]

            self.assertEqual(statuses(), ["observed_pass"] * 2)
            record["shared"]["instance"] = "c" * 32
            (folder / "bom.json").write_text(json.dumps(record))
            self.assertEqual(statuses(), ["unverified"] * 2)
            del record["shared"]
            (folder / "bom.json").write_text(json.dumps(record))
            self.assertEqual(statuses(), ["unverified"] * 2)
            with self.assertRaises(ValueError):
                evidence.validate(record, plan, target, self.dispatch + "/current")

    def test_one_batch_and_exact_coverage(self):
        env = {"PLAYBOOK_INPUT": ",".join(pilot.BOOKS), "PLATFORMS": "linux", "DEVICES": "halo"}
        batch = {"playbooks": list(pilot.BOOKS), "arch": "halo", "platform": "linux"}
        with patch.dict(os.environ, env):
            pilot.validate_scope([batch])
            for bad in (
                [],
                [batch, batch],
                [{**batch, "playbooks": pilot.BOOKS[:-1]}],
                [{**batch, "arch": "halo_box"}],
                [{**batch, "platform": "windows"}],
            ):
                with self.assertRaises(ValueError):
                    pilot.validate_scope(bad)

    def test_real_interpreter_round_trip_without_torch(self):
        platform = "windows" if sys.platform == "win32" else "linux"
        path = runner.find_playbook_path(pilot.BOOKS[0])
        with contextlib.redirect_stdout(io.StringIO()):
            tests = runner.extract_tests(path / "README.md", platform, "halo")
        env = {
            "PLAYBOOK_REF": self.dispatch + "/current",
            "PLAYBOOK_REPO": pilot.SOURCE,
            "PLAYBOOK_SHA": self.plan["commit"],
        }
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
            directory = Path(tmp)
            with patch.object(pilot, "describe", return_value=self.target):
                rec = runtime.Recording(pilot.BOOKS[0], platform, "halo", "", directory, tests)
            self.assertIn("PIP_CONSTRAINT", rec.env)
            create = next(t.code for t in tests if t.id == "create-venv")
            if platform == "linux":
                self.assertIn(f"stack_frozen.py linux-venv {pilot.BOOKS[0]} current", create)
                root = Path(rec.env["PILOT_PYTHON_ROOT"])
                self.assertEqual(root.parent, Path(rec.tmp.name).resolve())
                self.assertEqual(rec.env["LD_LIBRARY_PATH"].split(os.pathsep)[0], str(root / "lib"))
            else:
                self.assertNotIn("linux-venv", create)
                self.assertNotIn("LD_LIBRARY_PATH", rec.env)
            self.assertIn("--report", next(t.code for t in tests if t.id == "install-deps"))
            venv.create(rec.venv, with_pip=True)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertTrue(rec.finish([runner.TestResult("create-venv", True, 0, "", "", 0)], directory))
            record = evidence.decode(out.getvalue())
            self.assertEqual(record, json.loads((directory / "bom.json").read_text()))
            self.assertTrue(record["runtime"]["venv"])
            self.assertFalse(record["runtime"]["gpu_ok"])
            self.assertIn("pip", record["runtime"]["packages"])
            self.assertNotIn(tmp, json.dumps(record))
