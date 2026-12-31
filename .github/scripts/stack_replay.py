# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Build a draft from a reviewed job BOM and replay it in a new venv.

Only wheel-complete, non-VCS observations are eligible. This command does not
promote versions or authenticate the producer of a result artifact.
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

import stack_build
import stack_evidence as evidence
import stack_pilot as pilot

PROBE = Path(__file__).with_name("stack_probe.py")


def draft(bom, plan, dispatch):
    (target,) = [t for t in plan["targets"] if (t["book"], t["os"]) == (bom["book"], bom["os"])]
    checked = evidence.validate(bom, plan, target, dispatch)
    if (
        not checked["verified"]
        or bom["native_pass"] is not True
        or bom["flaky"] is not False
        or bom["attempt"] != 1
        or not bom["run_id"]
        or not bom["execution_id"]
    ):
        raise ValueError("Need an independently checked first pass")
    runtime = checked["runtime"]
    if (target["profile"] != "shared" and not target.get("lock")) or runtime["git"]:
        raise ValueError("Legacy and Git inputs need an independently verified wheel build")
    packages = runtime["packages"]
    wheels = checked["wheels"]
    seed = {k: packages[k] for k in ("pip", "setuptools") if k in packages and k not in wheels}
    if set(packages) - set(seed) != set(wheels):
        raise ValueError("Missing or extra wheel hashes. Never resolve a missing pin during replay.")
    return {
        "schema": 1,
        "book": target["book"],
        "inputs": target["inputs"],
        "source": plan["commit"],
        "os": target["os"],
        "device": target["device"],
        "locale": target["locale"],
        "python": runtime["python"],
        "abi": runtime["abi"],
        "seed": seed,
        "wheels": {name: [packages[name], sha] for name, sha in sorted(wheels.items())},
    }


def python_in(folder):
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(folder, *args):
    # Ignore user pip configuration, user site packages, and ambient resolver overrides.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PIP_", "PYTHON", "UV_"))}
    env["PIP_CONFIG_FILE"] = os.devnull
    return subprocess.run(
        [str(python_in(folder)), "-I", "-B", *args], env=env, capture_output=True, check=True, timeout=1800
    ).stdout


def install(folder, wheels, wheelhouse=None, *, target=None, report=None, check=True):
    versions = evidence.clean_map({k: v[0] for k, v in wheels.items()}, r"[A-Za-z0-9_.+!\-]{1,120}")
    hashes = evidence.clean_map({k: v[1] for k, v in wheels.items()}, "[0-9a-f]{64}")
    if not wheels:
        raise ValueError("Empty wheel set")
    text = "".join(f"{k}=={versions[k]} --hash=sha256:{hashes[k]}\n" for k in sorted(wheels))
    sources = (
        ["--no-index", "--find-links", str(wheelhouse.resolve(strict=True))]
        if wheelhouse
        else [
            "--index-url",
            "https://pypi.org/simple",
            "--extra-index-url",
            "https://stable.repo.amd.com/rocm/whl-next/",
        ]
    )
    with tempfile.TemporaryDirectory() as tmp:
        if not wheelhouse and "rocm" in wheels:
            built = Path(tmp) / "built"
            if versions["rocm"] != stack_build.VERSION or stack_build.build(built) != hashes["rocm"]:
                raise ValueError("Rebuilt ROCm differs from the recorded wheel")
            sources.extend(["--find-links", str(built)])
        path = Path(tmp) / "requirements.txt"
        path.write_text(text, encoding="utf-8")
        run(
            folder,
            "-m",
            "pip",
            "--disable-pip-version-check",
            "install",
            "--no-cache-dir",
            "--only-binary=:all:",
            "--require-hashes",
            "--no-deps",
            "--force-reinstall",
            "--no-compile",
            *(["--target", str(target)] if target else []),
            *(["--report", str(report)] if report else []),
            *sources,
            "-r",
            str(path),
        )
    if check and not target:
        run(folder, "-m", "pip", "check")


def replay(lock, folder, wheelhouse=None):
    if (lock["os"], lock["python"], lock["abi"]) != (
        platform.system().lower(),
        platform.python_version(),
        sys.implementation.cache_tag,
    ):
        raise ValueError("Use the recorded OS, Python and ABI")
    # Fail if anything (including a previously failed replay) already occupies this path.
    folder.mkdir()
    venv.create(folder, with_pip=True)
    install(folder, lock["wheels"], wheelhouse)
    runtime = evidence.project(json.loads(run(folder, str(PROBE)).splitlines()[-1]))
    expected = {**lock["seed"], **{k: v[0] for k, v in lock["wheels"].items()}}
    if (
        runtime["packages"] != expected
        or not runtime["consistent"]
        or not runtime["venv"]
        or runtime["duplicates"]
        or runtime["git"]
    ):
        raise ValueError("Installed inventory differs from the draft")
    return runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bom", type=Path, required=True)
    parser.add_argument("--dispatch", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--venv", type=Path, help="Optional fresh destination to install and probe")
    parser.add_argument(
        "--wheelhouse", type=Path, help="Use only these local wheels instead of public indexes"
    )
    opts = parser.parse_args()
    bom = json.loads(opts.bom.read_text(encoding="utf-8"))
    import stack_frozen

    lane = opts.dispatch.split("/")[-1]
    plan = stack_frozen.plan(lane, "shared" if "/shared/" in opts.dispatch else "clean", bom["device"])
    lock = draft(bom, plan, opts.dispatch)
    result = {"draft": lock, "digest": pilot.digest(lock), "promoted": False}
    if opts.venv:
        with tempfile.TemporaryDirectory() as tmp:
            house = opts.wheelhouse
            if house is None:
                data, selection = stack_frozen.select(bom["book"], bom["os"], lane, device=bom["device"])
                house = Path(tmp)
                stack_frozen.prepare(data, selection, house)
            runtime = replay(lock, opts.venv, house)
        if not runtime["gpu_ok"] or any(
            runtime[k] != bom["runtime"][k] for k in ("gfx", "driver", "hip", "kernel")
        ):
            raise SystemExit("Host or GPU probe differs from the recorded observation")
        result["replayed"] = runtime
    with opts.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)


if __name__ == "__main__":
    main()
