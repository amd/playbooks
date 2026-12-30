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
    def __init__(self, book, platform, device, locale, path, tests):
        ref = os.environ["PLAYBOOK_REF"]
        commit = pilot.git("rev-parse", "HEAD")
        if (
            not re.fullmatch(r"stack-pilot/record/[0-9]+/[0-9]+", ref)
            or os.environ.get("PLAYBOOK_REPO", "").removesuffix(".git") != pilot.SOURCE
            or os.environ.get("PLAYBOOK_SHA") != commit
            or device != "halo"
            or locale
            or platform != ("windows" if sys.platform == "win32" else "linux")
        ):
            raise ValueError("Wrong pilot source, OS, locale or device")
        data = pilot.intent()
        pilot.render(data, book, platform, tests)
        target = pilot.describe(data, book, platform, tests, path.resolve())
        self.record = {
            "schema": 1,
            "commit": commit,
            "dispatch": ref,
            "intent": pilot.digest(data),
            **{k: target[k] for k in ("book", "os", "locale", "device", "inputs")},
        }
        self.venv = path / "assets" / data["playbooks"][book]["venv"]
        if self.venv.exists() or self.venv.is_symlink():
            raise ValueError("Stale venv in pilot checkout")
        self.python = self.venv / ("Scripts/python.exe" if platform == "windows" else "bin/python")
        self.tmp = tempfile.TemporaryDirectory(prefix="pb-stack-")
        self.reports = []
        self.profile = data["profiles"][target["profile"]]
        constraint = Path(self.tmp.name) / "protected.txt"
        constraint.write_text(
            "".join(k + "==" + self.profile[k] + "\n" for k in pilot.AMD)
            + "".join(k + "\n" for k in self.profile["bootstrap"]),
            encoding="utf-8",
        )
        self.env = {
            "PIP_CONSTRAINT": str(constraint),
            "UV_CONSTRAINT": str(constraint),
            "PIP_REQUIRE_VIRTUALENV": "true",
            "PYTHONNOUSERSITE": "1",
        }
        for test in tests:
            if test.id not in ("install-pytorch", "install-deps"):
                continue
            lines = []
            for line in test.code.splitlines():
                if not line.startswith("python -m pip install "):
                    lines.append(line)
                    continue
                dest = Path(self.tmp.name) / f"report-{len(self.reports)}.json"
                self.reports.append(dest)
                lines.append(f'{line} --report "{dest}"')
            test.code = ("set -e\n" if platform == "linux" else "") + "\n".join(lines)

    def finish(self, results, directory):
        record = {
            **self.record,
            "steps": [[r.test_id, "skip" if r.skipped else "pass" if r.success else "fail"] for r in results],
            "wheels": {},
            "runtime": {},
        }
        try:
            if self.python.is_file():
                out = subprocess.run(
                    [str(self.python), "-I", str(Path(__file__).with_name("stack_probe.py"))],
                    capture_output=True,
                    timeout=120,
                    check=True,
                )
                record["runtime"] = evidence.project(json.loads(out.stdout.splitlines()[-1]))
                record["wheels"] = wheel_hashes(self.reports, record["runtime"]["packages"])
        except (ValueError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
            print("Stack evidence incomplete:", type(exc).__name__)
        finally:
            self.tmp.cleanup()
        (directory / "bom.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        for frame in evidence.frames(record):
            print(frame, flush=True)
        return bool(record["runtime"])
