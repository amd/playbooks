# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Resolve the shared base once per OS. Never submit jobs or publish a release here."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import stack_build
import stack_pilot as pilot

STABLE = "https://stable.repo.amd.com/rocm/whl-next/"
PYPI = "https://pypi.org/simple"
AMD_WHEELS = (
    *pilot.AMD,
    "rocm-sdk-core",
    "rocm-sdk-device-gfx1151",
    "rocm-sdk-libraries",
    "rocm-bootstrap",
    "triton",
    "amd-torch-device-gfx1151",
    "amd-torch-device-gfx115x",
    "amd-torchvision-device-gfx1151",
)
TRIPLES = {"linux": "x86_64-unknown-linux-gnu", "windows": "x86_64-pc-windows-msvc"}
BOOKS = pilot.BOOKS[:2]


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PIP_", "PYTHON", "UV_"))} | {
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }


def parse_versions(output, local):
    pins = {}
    for line in output.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line == "rocm @ " + local:
            name, version = "rocm", stack_build.VERSION
        else:
            found = re.fullmatch(r"([a-z0-9][a-z0-9-]*)==([0-9][A-Za-z0-9_.+!\-]*)", line)
            if not found:
                raise ValueError("Unexpected resolver output or direct URL")
            name, version = found.groups()
        if name in pins or name.startswith("nvidia-") or name == "pip":
            raise ValueError("Duplicate or disallowed package")
        pins[name] = version
    return pins


def resolve(specs, target, local, fixed):
    args = [
        "uv",
        "--no-config",
        "--no-progress",
        "--no-python-downloads",
        "pip",
        "compile",
        "-",
        "--no-build",
        "--python-version",
        "3.12",
        "--python-platform",
        TRIPLES[target],
        "--default-index",
        PYPI,
        "--no-annotate",
        "--no-header",
    ]
    for name in AMD_WHEELS:
        args.extend(["--find-links", STABLE + name + "/"])
    constraints = [f"{name}=={ver}" for name, ver in fixed.items() if name != "rocm"]
    with tempfile.TemporaryDirectory() as tmp:
        if constraints:
            path = Path(tmp) / "pinned.txt"
            path.write_text("\n".join(constraints) + "\n", encoding="utf-8")
            args.extend(["--constraints", str(path)])
        result = subprocess.run(
            args,
            input="\n".join([*specs, local]) + "\n",
            env=clean_env(),
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            timeout=300,
        )
    return parse_versions(result.stdout, local)


def group(data, target, rocm, control=None):
    """Do not float application dependencies when testing a change to the AMD base."""
    profile = data["profiles"]["shared"]
    if profile["index"] != STABLE or any(data["playbooks"][k]["profile"] != "shared" for k in BOOKS):
        raise ValueError("Unexpected pilot base")
    local = rocm.resolve(strict=True).as_uri()

    def freeze(pins):
        return {name: v for name, v in pins.items() if name not in AMD_WHEELS}

    steps = pilot.commands(data, BOOKS[0], target)
    base = resolve(
        [q for _, _, specs in steps[:-1] for q in specs],
        target,
        local,
        freeze(control["base"]) if control else {},
    )
    if not all(base.get(k) == profile[k] for k in pilot.AMD) or base.get("rocm") != stack_build.VERSION:
        raise ValueError("Resolver drifted from the selected ROCm profile")
    consumers = {}
    for book in BOOKS:
        fixed = freeze(control["consumers"][book]) if control else {}
        requirements = pilot.commands(data, book, target)
        pins = resolve([q for _, _, specs in requirements for q in specs], target, local, {**fixed, **base})
        if not base.items() <= pins.items() or (control and freeze(pins) != fixed):
            raise ValueError("Consumer changed the base or floated unrelated dependencies")
        consumers[book] = pins
    return {"base": base, "consumers": consumers}


def download(pins, house):
    """Fetch only the selected native wheels. Keep AMD and PyPI sources separate."""
    from email.parser import BytesParser
    from hashlib import file_digest
    from zipfile import ZipFile

    for amd, source in ((True, STABLE), (False, PYPI)):
        specs = [f"{k}=={v}" for k, v in pins.items() if k != "rocm" and (k in AMD_WHEELS) == amd]
        if specs:
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "pip",
                    "download",
                    "--only-binary=:all:",
                    "--no-deps",
                    "--no-cache-dir",
                    "--progress-bar",
                    "off",
                    "--index-url",
                    source,
                    "--dest",
                    str(house),
                    *specs,
                ],
                env=clean_env(),
                stdout=subprocess.DEVNULL,
                check=True,
                timeout=1200,
            )
    wheels = {}
    for wheel in house.glob("*.whl"):
        name, version = wheel.name.split("-")[:2]
        name = name.lower().replace("_", "-")
        if pins.get(name) != version:
            continue
        if name in wheels:
            raise ValueError("More than one native wheel for the same pin")
        with ZipFile(wheel) as archive:
            (meta,) = [
                item
                for item in archive.namelist()
                if item.endswith(".dist-info/METADATA") and item.count("/") == 1
            ]
            fields = BytesParser().parsebytes(archive.read(meta))
        if re.sub(r"[-_.]+", "-", fields["Name"]).lower() != name or fields["Version"] != version:
            raise ValueError("Wheel metadata does not match selected version")
        with wheel.open("rb") as f:
            wheels[name] = [version, file_digest(f, "sha256").hexdigest()]
    if pins.keys() != wheels.keys():
        raise ValueError(f"Missing wheels for {sorted(pins.keys() - wheels.keys())}")
    return dict(sorted(wheels.items()))
