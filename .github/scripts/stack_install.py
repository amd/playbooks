# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Hosted package checks. This never claims a GPU, README or release pass."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import venv
from pathlib import Path

import stack_build
import stack_candidate as candidate
import stack_pilot as pilot
import stack_replay as replay
import stack_resolve as resolver

INVENTORY = """
import importlib.metadata as metadata
import importlib.util
import json, re, sys
from pathlib import Path
local = Path(sys.prefix).resolve()
base = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else None
packages, inherited = {}, []
for dist in metadata.distributions():
    name = re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
    if name in packages:
        raise ValueError("Duplicate package")
    packages[name] = dist.version
    location = Path(dist.locate_file("")).resolve()
    if base and location.is_relative_to(base):
        inherited.append(name)
    elif not location.is_relative_to(local):
        raise ValueError("Unexpected install location")
for name in ("torch", "torchvision", "torchaudio"):
    if not Path(importlib.util.find_spec(name).origin).resolve().is_relative_to(base or local):
        raise ValueError("Incorrect module origin")
print(json.dumps([packages, inherited]))
"""
TENSOR = """
import torch
assert torch.version.hip and (torch.ones(2, device="cpu")+1).sum().item() == 4
print("ok")
"""


def fingerprint(base):
    files = {}
    for p in base.rglob("*"):
        if p.is_symlink():
            raise ValueError("Unexpected link in shared base")
        if p.is_file():
            with p.open("rb") as f:
                files[p.relative_to(base)] = hashlib.file_digest(f, "sha256").digest()
    if not files:
        raise ValueError("Empty shared base")
    return files


def trial(wheels, house, base=None, inherited=()):
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / "v"
        venv.create(env, with_pip=True)
        if base:
            site = Path(
                replay.run(env, "-c", "import sysconfig;print(sysconfig.get_path('purelib'))")
                .decode()
                .strip()
            )
            (site / "pilot.pth").write_text(
                f"import site; site.addsitedir({str(base)!a})\n", encoding="ascii"
            )
        replay.install(env, {k: v for k, v in wheels.items() if k not in inherited}, house)
        packages, shared = json.loads(replay.run(env, "-c", INVENTORY, *([str(base)] if base else [])))
        seed = packages.pop("pip")
        if packages != {k: v[0] for k, v in wheels.items()} or set(shared) != set(inherited):
            raise ValueError("Inventory or module location mismatch")
        if base:
            protected = Path(tmp) / "protected.txt"
            protected.write_text("".join(f"{name}=={wheels[name][0]}\n" for name in inherited))
            try:
                replay.run(
                    env,
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--find-links",
                    str(house),
                    "-c",
                    str(protected),
                    "torch<2.12",
                )
            except subprocess.CalledProcessError as exc:
                if b"ResolutionImpossible" not in exc.stderr:
                    raise
            else:
                raise ValueError("Conflicting torch request was accepted")
        # A hosted Windows machine may lack the driver DLLs. Keep that distinct from
        # pip consistency, and never export a raw import exception or a machine path.
        try:
            cpu = replay.run(env, "-c", TENSOR).strip().endswith(b"ok")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            cpu = False
        return {
            "inventory": "matched",
            "pip_check": True,
            "inherited": len(shared),
            "pip": seed,
            "cpu_tensor": cpu,
            "seconds": round(time.monotonic() - start, 2),
        }


def exercise(root, house, group, targets, previous=None):
    base_names = group["base"]
    rows = {}
    for book, pins in group["consumers"].items():
        name = book if not previous else book + " (candidate)"
        print("Preparing", name, len(pins), "native wheels", flush=True)
        wheels = resolver.download(pins, house)
        if previous:
            before = previous[book]["wheels"]
            for k, v in before.items():
                if k not in resolver.AMD_WHEELS and wheels.get(k) != v:
                    raise ValueError("Non-AMD artifact changed between trials")
        rows[book] = {"inputs": targets[book]["inputs"], "wheels": wheels, "digest": pilot.digest(wheels)}
        print("Replaying", name, "in a fresh environment", flush=True)
        rows[book]["clean"] = trial(wheels, house)
    common = {k: rows[resolver.BOOKS[0]]["wheels"][k] for k in base_names}
    if any(not common.items() <= row["wheels"].items() for row in rows.values()):
        raise ValueError("Shared wheel mismatch")
    with tempfile.TemporaryDirectory(dir=root) as d:
        base = Path(d) / "base"
        with tempfile.TemporaryDirectory() as builder:
            env = Path(builder) / "v"
            venv.create(env, with_pip=True)
            replay.install(env, common, house, target=base)
        initial = fingerprint(base)
        size = sum((base / p).stat().st_size for p in initial)
        for p in initial:
            file = base / p
            file.chmod(file.stat().st_mode & ~0o222)
        try:
            for book, row in rows.items():
                print("Checking shared imports", book, flush=True)
                row["shared"] = trial(row["wheels"], house, base, common)
                if row["shared"]["cpu_tensor"] != row["clean"]["cpu_tensor"]:
                    raise ValueError("Shared and isolated torch behavior differs")
                if fingerprint(base) != initial:
                    raise ValueError("Consumer modified the shared base")
                row["base_bytes"] = size
                row["base_digest"] = pilot.digest(common)
        finally:
            if os.name == "nt":
                for p in initial:
                    (base / p).chmod(stat.S_IWRITE | stat.S_IREAD)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    system = platform.system().lower()
    if sys.version_info[:2] != (3, 12) or system not in pilot.PLATFORMS:
        raise ValueError("Expected native CPython 3.12 on Linux or Windows")
    source = args.wheel_dir / stack_build.WHEEL
    stack_build.check_wheel(source)
    data = pilot.intent()
    proposal = candidate.candidate("cp312", candidate.fetch)
    report = {
        "schema": 1,
        "commit": pilot.git("rev-parse", "HEAD"),
        "os": system,
        "python": platform.python_version(),
        "device_target": "gfx1151",
        "gpu_tested": False,
        "promoted": False,
        "trials": {},
    }
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        house = root / "wheels"
        house.mkdir()
        rocm = house / stack_build.WHEEL
        shutil.copyfile(source, rocm)
        control = resolver.group(data, system, rocm)
        for lane, manifest in (("current", data), ("candidate", proposal)):
            if lane == "candidate" and data == proposal:
                report["candidate_skipped"] = "no change in AMD versions"
                break
            group = control if lane == "current" else resolver.group(proposal, system, rocm, control)
            targets = {t["book"]: t for t in pilot.plan(manifest)["targets"] if t["os"] == system}
            report["trials"][lane] = exercise(root, house, group, targets, report["trials"].get("current"))
            args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for lane, rows in report["trials"].items():
        for name, row in rows.items():
            print(
                lane,
                name,
                len(row["wheels"]),
                "wheels",
                row["shared"]["inherited"],
                "shared. CPU tensor:",
                row["clean"]["cpu_tensor"],
                "GPU untested",
            )


if __name__ == "__main__":
    main()
