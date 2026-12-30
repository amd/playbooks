# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Build the fixed Unsloth revision and test it separately from the shared profile."""

import argparse
import json
import platform
import sys
import tempfile
from pathlib import Path

import stack_build as build
import stack_install
import stack_pilot as pilot
import stack_resolve as resolver

INDEX = "https://repo.amd.com/rocm/whl-multi-arch/"
FAMILY = tuple(
    "amd-torch-device-gfx11" if name == "amd-torch-device-gfx115x" else name for name in pilot.AMD_WHEELS
)
BOOK = pilot.BOOKS[2]
TOOLS = (
    "setuptools==84.1.0 --hash=sha256:5231689c6ac8156cd155cfb98c3fd6fb252c3e7e9bd3d78b64d3c55f132624c9\n"
    "setuptools-scm==9.2.2 --hash=sha256:30e8f84d2ab1ba7cb0e653429b179395d0c33775d54807fc5f1dd6671801aef7\n"
    "packaging==26.2 --hash=sha256:5fc45236b9446107ff2415ce77c807cee2862cb6fac22b8a73826d0693b0980e\n"
)


def sources(data, house):
    profile = data["profiles"]["unsloth"]
    item = data["playbooks"][BOOK]
    pilot.commands(data, BOOK, "linux")
    version = profile["torch"].split("+rocm")[1]
    if profile["index"] != INDEX or item["profile"] != "unsloth" or version != "7.14.0":
        raise ValueError("Unexpected legacy source")
    archive = f"rocm-{version}.tar.gz"
    build.build_sdist(house, INDEX + archive, profile["rocm_sha256"], archive, build.TOOLS)
    rocm = house / f"rocm-{version}-py3-none-any.whl"
    build.check_wheel(rocm, version)
    rev = item["packages"][0].split("@")[-1]
    build.build_sdist(
        house,
        "https://codeload.github.com/unslothai/unsloth/tar.gz/" + rev,
        item["sdist_sha256"],
        "unsloth-source.tar.gz",
        TOOLS,
        limit=128 * 1024 * 1024,
    )
    (wheel,) = house.glob("unsloth-*-py3-none-any.whl")
    return rocm, wheel


def resolve(data, system, rocm, wheel):
    steps = pilot.commands(data, BOOK, system)
    local = {
        "rocm @ " + rocm.resolve().as_uri(): ("rocm", rocm.name.split("-")[1]),
        "unsloth @ " + wheel.resolve().as_uri(): ("unsloth", wheel.name.split("-")[1]),
    }
    specs = [s for _, _, reqs in steps for s in reqs if not s.startswith("unsloth[amd] @")]
    specs.extend([rocm.resolve().as_uri(), "unsloth[amd] @ " + wheel.resolve().as_uri()])
    pins = resolver.resolve(specs, system, local, {}, index=INDEX, amd=FAMILY)
    expected = {k: data["profiles"]["unsloth"][k] for k in pilot.AMD}
    expected.update(dict(local.values()))
    if (
        not expected.items() <= pins.items()
        or "amd-torch-device-gfx11" not in pins
        or "unsloth-zoo" not in pins
    ):
        raise ValueError("Missing legacy pins or device dependencies")
    return pins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    system = platform.system().lower()
    if sys.version_info[:2] != (3, 12) or system not in pilot.PLATFORMS:
        raise ValueError("Expected native Python 3.12 on Linux or Windows")
    data = pilot.intent()
    plan = pilot.plan()
    (target,) = [t for t in plan["targets"] if t["book"] == BOOK and t["os"] == system]
    with tempfile.TemporaryDirectory() as tmp:
        house = Path(tmp)
        print("Building the isolated ROCm and Unsloth wheels", flush=True)
        rocm, wheel = sources(data, house)
        pins = resolve(data, system, rocm, wheel)
        print("Fetching", len(pins), "legacy profile wheels", flush=True)
        wheels = resolver.download(pins, house, index=INDEX, family=FAMILY, built=("rocm", "unsloth"))
        result = stack_install.trial(wheels, house)
        doc = {
            "schema": 1,
            "commit": plan["commit"],
            "os": system,
            "python": platform.python_version(),
            "device_target": "gfx1151",
            "book": BOOK,
            "inputs": target["inputs"],
            "git": data["playbooks"][BOOK]["packages"][0].split("@")[-1],
            "wheels": wheels,
            "digest": pilot.digest(wheels),
            "clean": result,
            "gpu_tested": False,
            "promoted": False,
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(system, BOOK, len(wheels), "isolated wheels. CPU tensor:", result["cpu_tensor"], "GPU untested")


if __name__ == "__main__":
    main()
