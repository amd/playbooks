# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Current-stack device wheels. Keep common and app pins from the hosted lock."""

import json
from pathlib import Path

# Exact targets from playbooks/dependencies/pytorch.md, never broker tag families.
TARGETS = {
    "halo": "gfx1151",
    "grgh": "gfx1151",
    "stx": "gfx1150",
    "krk": "gfx1152",
    "rx7900xt": "gfx1100",
    "rx9070xt": "gfx1201",
    "r9700": "gfx1201",
}
FAMILY = {
    "gfx1150": "gfx115x", "gfx1151": "gfx115x", "gfx1152": "gfx115x",
    "gfx1100": "gfx110x", "gfx1201": "gfx12-0",
}
LOCK = Path(__file__).resolve().parents[2] / "stack/device-lock.json"


def device_wheels(gfx):
    return {
        f"amd-torch-device-{gfx}": "torch",
        f"amd-torch-device-{FAMILY[gfx]}": "torch",
        f"amd-torchvision-device-{gfx}": "torchvision",
        f"rocm-sdk-device-{gfx}": "rocm",
    }


def extend(data, lock, device):
    import stack_pilot as pilot

    if device not in TARGETS or lock["book"] not in pilot.BOOKS[:2] or lock["lane"] != "current":
        raise ValueError("Only the current PyTorch pair has additional device locks")
    gfx = TARGETS[device]
    data = {**data, "device": device, "gfx": gfx}
    lock = {**lock, "device": device, "gfx": gfx}
    if gfx == "gfx1151":
        return data, lock
    doc = json.loads(LOCK.read_text(encoding="utf-8"))
    if doc["schema"] != 1 or doc["intent"] != pilot.digest(pilot.intent()):
        raise ValueError("Stale device wheel lock")
    entry = doc["systems"][lock["os"]][gfx]
    expected = {**device_wheels(gfx), "rocm": "rocm"}
    replacements = entry["wheels"]
    if set(replacements) != set(expected) or any(
        replacements[name][0] != lock["wheels"][source][0] for name, source in expected.items()
    ):
        raise ValueError("Unexpected device package set")
    remove = set(device_wheels("gfx1151")) | {"rocm"}
    wheels = {k: w for k, w in lock["wheels"].items() if k not in remove}
    if not remove <= set(lock["base"]) or wheels.keys() & replacements.keys():
        raise ValueError("Device pins shadow a package")
    wheels.update(replacements)
    digest = pilot.digest(wheels)
    if digest != entry["digests"][lock["book"]]:
        raise ValueError("Changed device wheel digest")
    return data, {
        **lock, "digest": digest, "wheels": wheels,
        "base": sorted((set(lock["base"]) - remove) | replacements.keys()),
    }
