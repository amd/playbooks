# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Exercise the pilot installation steps without a lab or GPU claim."""

import argparse
import contextlib
import io
import json
import os
import platform
import re
import tempfile
import venv
from pathlib import Path

import run_playbook_tests as runner
import stack_evidence as evidence
import stack_frozen as frozen
import stack_install
import stack_pilot as pilot
from stack_runtime import Recording


def check(target, lane, cache):
    book, system = target["book"], target["os"]
    data, lock = frozen.select(book, system, lane)
    path = runner.find_playbook_path(book, pilot.ROOT)
    with contextlib.redirect_stdout(io.StringIO()):
        tests = runner.extract_tests(path / "README.md", system, "halo")
    # Match the depth of the normal assets directory in a disposable workspace.
    with tempfile.TemporaryDirectory(dir=pilot.ROOT) as tmp:
        work = Path(tmp) / "suite" / book
        folder = work / "assets" / data["playbooks"][book]["venv"]
        folder.parent.mkdir(parents=True)
        rec = Recording(book, system, "halo", "", path, tests, workspace=work)
        if rec.record["inputs"] != target["inputs"]:
            raise ValueError("Runner and controller disagree on executable inputs")
        if system == "linux":
            (create,) = [test for test in tests if test.id == "create-venv"]
            if not runner.run_test(create, work, work, rec.env).success:
                raise ValueError("Failed to create the locked Linux venv")
        else:
            venv.create(folder, with_pip=True)
        results = []
        for test in tests:
            if test.id not in ("install-pytorch", "install-deps"):
                continue
            print(book, system, lane, test.id, flush=True)
            test.code += f' --wheelhouse "{cache}"'
            with contextlib.redirect_stdout(io.StringIO()):
                result = runner.run_test(test, work, work, rec.env)
            if not result.success:
                # Keep raw pip output out of the report, including URLs and local paths.
                reason = "timeout" if result.timed_out else "installer error"
                for message in (
                    "Rebuilt or downloaded wheel changed",
                    "Unexpected packages before workload",
                    "Recorded wheel version",
                    "Expected a clean venv",
                    "Package source changed",
                ):
                    if message in result.stderr:
                        reason = message
                frames = re.findall(r'([a-z_]+[.]py)", line ([0-9]+)', result.stderr)
                places = [f"{name}:{line}" for name, line in frames if name.startswith("stack_")]
                raise RuntimeError(f"{test.id} failed ({reason}, exit {result.exit_code}, frames {places})")
            results.append(result)
        # finish() releases the private interpreter as well as the wheel reports.
        if not rec.probe("-c", stack_install.TENSOR).strip().endswith(b"ok"):
            raise ValueError("CPU tensor check failed")
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            complete = rec.finish(results, work)
        row = evidence.decode(stream.getvalue())
        if (
            not complete
            or row["lock"] != target["lock"]
            or not frozen.matches(lock, row["runtime"], row["wheels"])
            or not row["runtime"]["consistent"]
            or row["runtime"]["duplicates"]
            or not row["runtime"]["venv"]
            or row["steps"] != [["install-pytorch", "pass"], ["install-deps", "pass"]]
        ):
            raise ValueError("Incomplete or mismatched package evidence")
        return {
            "book": book,
            "os": system,
            "lane": lane,
            "inputs": target["inputs"],
            "digest": row["lock"],
            "wheel_count": len(row["wheels"]),
            "pip_check": True,
            "cpu_tensor": True,
            "gpu_workload": "untested",
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=("shared", "unsloth"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    system = platform.system().lower()
    os.environ.update(PLAYBOOK_REPO=pilot.SOURCE, PLAYBOOK_SHA=pilot.git("rev-parse", "HEAD"))
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for lane in frozen.LANES:
            os.environ["STACK_SET"] = lane
            os.environ["PLAYBOOK_REF"] = pilot.dispatch_id()
            for t in frozen.plan(lane)["targets"]:
                if t["profile"] == args.profile and t["os"] == system:
                    results.append(check(t, lane, Path(tmp)))
    if len(results) != (4 if args.profile == "shared" else 1):
        raise ValueError("Incomplete hosted replay")
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(
        json.dumps({"commit": os.environ["PLAYBOOK_SHA"], "entries": results, "promoted": False}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(len(results), "exact package replays passed. GPU workloads untested.")


if __name__ == "__main__":
    main()
