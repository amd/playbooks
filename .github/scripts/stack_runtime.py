# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Opt-in hooks for the Halo runner. No CI secrets or raw pip URLs in records."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import stack_evidence as evidence
import stack_frozen as frozen
import stack_pilot as pilot


def wheel_hashes(reports, installed):
    wheels = {}
    for path in reports:
        if not path.is_file():
            continue
        for item in json.loads(path.read_text(encoding="utf-8"))["install"]:
            name = re.sub(r"[-_.]+", "-", item["metadata"]["name"]).lower()
            info = item.get("download_info", {})
            sha = info.get("archive_info", {}).get("hashes", {}).get("sha256")
            if (
                sha
                and info.get("url", "").split("?")[0].endswith(".whl")
                and item["metadata"]["version"] == installed.get(name)
            ):
                wheels[name] = sha
            else:
                wheels.pop(name, None)
    return evidence.clean_map(wheels, "[a-f0-9]{64}")


class Recording:
    def __init__(self, book, platform, device, locale, path, tests, *, workspace=None):
        ref = os.environ["PLAYBOOK_REF"]
        commit = pilot.git("rev-parse", "HEAD")
        if (
            not re.fullmatch(r"stack-pilot/record/[0-9]+/[0-9]+/(shared/)?(current|candidate)", ref)
            or os.environ.get("PLAYBOOK_REPO", "").removesuffix(".git") != pilot.SOURCE
            or os.environ.get("PLAYBOOK_SHA") != commit
            or (device != "halo" and "/shared/" not in ref)
            or locale
            or platform != ("windows" if sys.platform == "win32" else "linux")
        ):
            raise ValueError("Wrong pilot source, OS, locale or device")
        data, lock = frozen.select(book, platform, ref.split("/")[-1], device=device)
        pilot.render(data, book, platform, tests)
        layout = "shared" if "/shared/" in ref else "clean"
        self.shared_lock = lock if layout == "shared" else None
        target = frozen.bind(pilot.describe(data, book, platform, tests, path.resolve()), lock, layout)
        self.record = {
            "schema": 1,
            "commit": commit,
            "dispatch": ref,
            "intent": pilot.digest(data),
            "lock": lock["digest"],
            **{k: target[k] for k in ("book", "os", "locale", "device", "inputs")},
        }
        self.venv = (workspace or path) / "assets" / data["playbooks"][book]["venv"]
        if self.venv.exists() or self.venv.is_symlink():
            raise ValueError("Stale venv in pilot checkout")
        self.python = self.venv / ("Scripts/python.exe" if platform == "windows" else "bin/python")
        self.tmp = tempfile.TemporaryDirectory(prefix="pb-stack-")
        self.reports = []
        constraint = Path(self.tmp.name) / "protected.txt"
        constraint.write_text(
            "".join(k + "==" + v[0] + "\n" for k, v in lock["wheels"].items()),
            encoding="utf-8",
        )
        self.env = {
            "PIP_CONSTRAINT": str(constraint),
            "UV_CONSTRAINT": str(constraint),
            "PIP_REQUIRE_VIRTUALENV": "true",
            "PYTHONNOUSERSITE": "1",
        }
        if platform == "linux":
            # The hosted build normally finds libpython under /opt/hostedtoolcache.
            # Point only the playbook subprocesses and probe at this private copy.
            root = Path(self.tmp.name).resolve() / "cpython"
            self.env["PILOT_PYTHON_ROOT"] = str(root)
            paths = [str(root / "lib"), os.environ.get("LD_LIBRARY_PATH")]
            self.env["LD_LIBRARY_PATH"] = os.pathsep.join(p for p in paths if p)
            (create,) = [t for t in tests if t.id == "create-venv"]
            create.code = f"python3 ../../../../.github/scripts/stack_frozen.py linux-venv {book} {lock['lane']} --device {device}"
        for step, command in zip(("install-pytorch", "install-deps"), target["commands"], strict=True):
            (test,) = [t for t in tests if t.id == step]
            dest = Path(self.tmp.name) / f"report-{len(self.reports)}.json"
            self.reports.append(dest)
            test.code = f'{command} --report "{dest}"'

    def probe(self, *args):
        return subprocess.run(
            [str(self.python), "-I", "-B", *args],
            env={**os.environ, **self.env},
            capture_output=True,
            timeout=120,
            check=True,
        ).stdout

    def finish(self, results, directory):
        record = {
            **self.record,
            "steps": [[r.test_id, "skip" if r.skipped else "pass" if r.success else "fail"] for r in results],
            "wheels": {},
            "runtime": {},
        }
        try:
            if self.python.is_file():
                args = [str(Path(__file__).with_name("stack_probe.py"))]
                reports = self.reports
                if self.shared_lock:
                    import stack_shared

                    base, hashes, proof = stack_shared.finish(
                        self.venv, self.shared_lock, reports[0], self.probe
                    )
                    args.append(str(base))
                    reports = reports[1:]
                    record["shared"] = proof
                    record["wheels"] = hashes
                out = self.probe(*args)
                record["runtime"] = evidence.project(json.loads(out.splitlines()[-1]))
                local = wheel_hashes(reports, record["runtime"]["packages"])
                if local.keys() & record["wheels"].keys():
                    record["runtime"] = {}
                    raise ValueError("Application installed a base package")
                record["wheels"].update(local)
        except (ValueError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
            print("Stack evidence incomplete:", type(exc).__name__)
        finally:
            self.tmp.cleanup()
        (directory / "bom.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        for frame in evidence.frames(record):
            print(frame, flush=True)
        return bool(record["runtime"])
