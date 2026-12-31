# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Export the hosted inventories as draft inputs. They confer no release status."""

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import stack_devices as devices
import stack_pilot as pilot

LOCK = pilot.ROOT / "stack/hosted-lock.json"
LANES = ("current", "candidate")
# The hosted Linux interpreter includes the lock's exact ensurepip seed.
LINUX_PYTHON = "3.12.16"
LINUX_URL = (
    "https://github.com/actions/python-versions/releases/download/"
    "3.12.16-40260402378/python-3.12.16-linux-24.04-x64.tar.gz"
)
LINUX_SHA256 = "dec61ed20cd3e71143f1642ef9966945dea8ae4f3e96b306205a710da4f2191a"

# These names reproduce the measured base digest from the hosted run. The
# generator refuses to infer membership from a coincidental version match.
BASE = {
    "filelock",
    "fsspec",
    "jinja2",
    "markupsafe",
    "mpmath",
    "networkx",
    "numpy",
    "pillow",
    "rocm",
    "setuptools",
    "sympy",
    "typing-extensions",
    *pilot.AMD_WHEELS,
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def export(root, run):
    import stack_compat as compat

    (preview_path,) = root.rglob("candidate.json")
    (summary_path,) = root.rglob("compatibility.json")
    preview = read(preview_path)
    shared = [read(f) for f in root.rglob("inventory.json")]
    legacy = [read(f) for f in root.rglob("isolated.json")]
    summary = compat.summarize(preview, shared, legacy)
    if summary != read(summary_path) or any(
        not tr["cpu_tensor"] for e in summary["entries"] for tr in e["trials"].values()
    ):
        raise ValueError("Need complete, consistent package checks on both systems")
    lock = {
        "schema": 1,
        "status": "hosted_only",
        "source": summary["source"],
        "run": run,
        "intent": preview["current"],
        "candidate": {k: preview["shared"][k] for k in pilot.AMD}
        if preview["current"] != preview["proposed"]
        else None,
        "systems": {},
    }
    for doc in shared:
        system = doc["os"]
        (isolated,) = [row for row in legacy if row["os"] == system]
        trials = doc["trials"]
        first = trials["current"][pilot.BOOKS[0]]
        row = {
            "python": doc["python"],
            "pip": first["clean"]["pip"],
            "base": {},
            "extras": {},
            "isolated": isolated["wheels"],
            "digests": {"current": {pilot.BOOKS[2]: isolated["digest"]}},
        }
        if isolated["clean"]["pip"] != row["pip"]:
            raise ValueError("Mismatched installer")
        for lane, entries in trials.items():
            for book, tr in entries.items():
                core = {k: v for k, v in tr["wheels"].items() if k in BASE}
                if (
                    pilot.digest(core) != tr["base_digest"]
                    or len(core) != tr["shared"]["inherited"]
                    or tr["clean"]["pip"] != row["pip"]
                    or tr["shared"]["pip"] != row["pip"]
                ):
                    raise ValueError("Base or installer differs from the measured one")
                extras = {k: v for k, v in tr["wheels"].items() if k not in core}
                if (
                    row["extras"].setdefault(book, extras) != extras
                    or row["base"].setdefault(lane, core) != core
                ):
                    raise ValueError("Mixed base or unexpected application update")
                row["digests"].setdefault(lane, {})[book] = tr["digest"]
        lock["systems"][system] = row
    return lock


def write_lock(lock, path):
    raw = json.dumps(lock, sort_keys=True, indent=2)
    # One package per line keeps version and hash changes reviewable together.
    raw = re.sub(r'\[\s*("[^"]+"),\s*("[0-9a-f]{64}")\s*\]', r"[\1, \2]", raw)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(raw + "\n")


def select(book, system, lane, lock=None, *, device="halo"):
    import stack_evidence as evidence

    lock = read(LOCK) if lock is None else lock
    data = pilot.intent()
    if (
        lock["schema"] != 1
        or lock["status"] != "hosted_only"
        or lock["intent"] != pilot.digest(data)
        or not re.fullmatch("[a-f0-9]{40}", lock["source"])
        or not re.fullmatch("[0-9]+", str(lock["run"]))
        or set(lock["systems"]) != set(pilot.PLATFORMS)
        or lane not in LANES
        or book not in pilot.BOOKS
    ):
        raise ValueError("Stale or unexpected hosted lock")
    doc = lock["systems"][system]
    if lane == "candidate":
        if book == pilot.BOOKS[2] or not lock["candidate"] or set(lock["candidate"]) != set(pilot.AMD):
            raise ValueError("No candidate for this profile")
        data["profiles"]["shared"].update(lock["candidate"])
    pilot.commands(data, book, system)
    if book == pilot.BOOKS[2]:
        wheels = doc["isolated"]
        base = {k: v for k, v in wheels.items() if k in BASE or k == "amd-torch-device-gfx11"}
    else:
        base = doc["base"][lane]
        if base.keys() & doc["extras"][book].keys():
            raise ValueError("Application shadows the base")
        wheels = {**base, **doc["extras"][book]}
    if not all(isinstance(v, list) and len(v) == 2 for v in wheels.values()):
        raise ValueError("Malformed wheel row")
    evidence.clean_map({k: v[0] for k, v in wheels.items()}, r"[0-9][a-zA-Z0-9_.+!\-]*")
    evidence.clean_map({k: v[1] for k, v in wheels.items()}, "[a-f0-9]{64}")
    profile = data["profiles"][data["playbooks"][book]["profile"]]
    digest = pilot.digest(wheels)
    if (
        digest != doc["digests"][lane][book]
        or any(base[k][0] != profile[k] for k in pilot.AMD)
        or "pip" in wheels
        or not re.fullmatch(r"3\.12\.\d+", doc["python"])
    ):
        raise ValueError("Wheel set differs from hosted evidence")
    selected = {
        "device": "halo",
        "gfx": "gfx1151",
        "book": book,
        "os": system,
        "lane": lane,
        "digest": digest,
        "wheels": wheels,
        "base": sorted(base),
        "python": doc["python"],
        "pip": doc["pip"],
        "run": lock["run"],
        "source": lock["source"],
    }
    if device != "halo":
        data, selected = devices.extend(data, selected, device)
        evidence.clean_map({k: v[1] for k, v in selected["wheels"].items()}, "[a-f0-9]{64}")
    return data, selected


def bind(target, lock, layout="clean"):
    if lock["device"] != target["device"]:
        raise ValueError("Package lock for another device")
    if layout == "shared":
        import stack_shared

        stack_shared.base_key(lock)
    elif layout != "clean":
        raise ValueError("Unknown installation layout")
    source = pilot.git(
        "ls-tree",
        "-r",
        "HEAD",
        "--",
        *[".github/scripts/stack_" + k + ".py" for k in ("frozen", "resolve", "legacy", "replay", "shared", "install", "devices")],
    )
    commands = [
        f"python ../../../../.github/scripts/stack_frozen.py install {target['book']} {target['os']} {lock['lane']} {part}"
        + (" --shared" if layout == "shared" else "")
        + (f" --device {lock['device']}" if lock["device"] != "halo" else "")
        for part in ("base", "extras")
    ]
    return {
        **target,
        "commands": commands,
        "lock": lock["digest"],
        "inputs": pilot.digest(
            [target["inputs"], source, commands, lock["digest"], lock["base"], lock["python"], lock["pip"]]
        ),
    }


def plan(lane, layout="clean", device="halo"):
    if device != "halo" and layout != "shared":
        raise ValueError("Additional devices require a shared installation")
    data, _ = select(pilot.BOOKS[0], "linux", lane, device=device)
    doc = pilot.plan(data)
    doc["lane"] = lane
    doc["layout"] = layout
    doc["targets"] = [
        bind(t, select(t["book"], t["os"], lane, device=device)[1], layout)
        for t in doc["targets"]
        if (lane == "current" or t["profile"] == "shared")
        and (layout != "shared" or t["profile"] == "shared")
    ]
    return doc


def matches(lock, runtime, hashes):
    expected = {k: v[0] for k, v in lock["wheels"].items()}
    return (
        runtime.get("abi") == "cpython-312"
        and runtime.get("os") == lock["os"]
        and runtime.get("python") == lock["python"]
        and runtime.get("packages") == {**expected, "pip": lock["pip"]}
        and not runtime.get("git")
        and hashes == {k: v[1] for k, v in lock["wheels"].items()}
    )


def prepare(data, lock, house):
    import stack_build
    import stack_legacy
    import stack_resolve

    pins = {k: v[0] for k, v in lock["wheels"].items()}
    if lock["book"] == pilot.BOOKS[2]:
        if not (house / ("rocm-" + pins["rocm"] + "-py3-none-any.whl")).exists():
            stack_legacy.sources(data, house)
        actual = stack_resolve.download(
            pins, house, index=stack_legacy.INDEX, family=stack_legacy.FAMILY, built=("rocm", "unsloth")
        )
    else:
        if not (house / stack_build.WHEEL).exists():
            stack_build.build_sdist(
                house, stack_build.SOURCE, stack_build.SHA256, stack_build.ARCHIVE, stack_build.TOOLS,
                gfx=lock["gfx"],
            )
            stack_build.check_wheel(house / stack_build.WHEEL, gfx=lock["gfx"])
        family = (*pilot.AMD_WHEELS, *devices.device_wheels(lock["gfx"]))
        actual = stack_resolve.download(pins, house, family=family)
    if actual != lock["wheels"]:
        changed = sorted(k for k in pins if actual.get(k) != lock["wheels"][k])
        raise ValueError(f"Rebuilt or downloaded wheel changed: {changed}")


def create_linux_venv(data, lock, root):
    """Keep the Python distribution private to this recording, including its shared library."""
    if (platform.system(), platform.machine(), lock["os"], lock["python"]) != (
        "Linux", "x86_64", "linux", LINUX_PYTHON
    ):
        raise ValueError("No pinned Linux interpreter for this target")
    folder = Path(data["playbooks"][lock["book"]]["venv"])
    if not re.fullmatch(r"[a-z0-9-]+", str(folder)) or folder.exists() or folder.is_symlink():
        raise ValueError("Expected a new pilot venv")
    root.mkdir()
    archive = root / "python.tar.gz"
    pilot.stack_build.download_verified(LINUX_URL, archive, LINUX_SHA256, 96 * 1024 * 1024)
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(root, filter="data")
    subprocess.run([root / "bin/python3.12", "-I", "-m", "venv", folder], check=True)
    seed = subprocess.check_output(
        [folder / "bin/python", "-I", "-c", "import platform, pip; print(platform.python_version(), pip.__version__)"],
        text=True,
    ).split()
    if seed != [lock["python"], lock["pip"]]:
        raise ValueError(f"Python and pip do not match the hosted lock: {seed}")
    print(f"Created isolated venv with Python {seed[0]} and pip {seed[1]}")


def install(data, lock, part, house, report, *, shared=False):
    import stack_replay as replay

    if (
        sys.prefix == sys.base_prefix
        or sys.implementation.cache_tag != "cpython-312"
        or platform.python_version() != lock["python"]
        or platform.system().lower() != lock["os"]
    ):
        raise ValueError(
            f"Expected a clean venv with {lock['os']} CPython {lock['python']}, "
            f"got {platform.system()} {sys.implementation.cache_tag} {platform.python_version()} "
            f"(venv={sys.prefix != sys.base_prefix})"
        )
    if shared:
        import stack_shared

        stack_shared.install(Path(sys.prefix), data, lock, part, house, report)
        return
    if part == "base":
        house.mkdir(exist_ok=True)
        prepare(data, lock, house)
    wheels = {k: v for k, v in lock["wheels"].items() if (k in lock["base"]) == (part == "base")}
    env = Path(sys.prefix)
    replay.install(env, wheels, house, report=report, check=part == "extras")
    if part == "extras":
        import stack_install

        packages, shared = json.loads(replay.run(env, "-c", stack_install.INVENTORY))
        if shared or packages != {**{k: v[0] for k, v in lock["wheels"].items()}, "pip": lock["pip"]}:
            raise ValueError("Unexpected packages before workload")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    generate = modes.add_parser("export")
    generate.add_argument("root", type=Path)
    generate.add_argument("--run", type=int, required=True)
    generate.add_argument("--out", type=Path, required=True)
    create = modes.add_parser("linux-venv")
    create.add_argument("book", choices=pilot.BOOKS)
    create.add_argument("lane", choices=LANES)
    create.add_argument("--device", choices=devices.TARGETS, default="halo")
    stage = modes.add_parser("install")
    stage.add_argument("book", choices=pilot.BOOKS)
    stage.add_argument("system", choices=pilot.PLATFORMS)
    stage.add_argument("lane", choices=LANES)
    stage.add_argument("part", choices=("base", "extras"))
    stage.add_argument("--shared", action="store_true")
    stage.add_argument("--device", choices=devices.TARGETS, default="halo")
    stage.add_argument("--report", type=Path, required=True)
    stage.add_argument("--wheelhouse", type=Path, help="Reusable scratch directory for hosted replay checks")
    args = parser.parse_args()
    if args.action == "export":
        write_lock(export(args.root, args.run), args.out)
        return
    if args.action == "linux-venv":
        data, lock = select(args.book, "linux", args.lane, device=args.device)
        create_linux_venv(data, lock, Path(os.environ["PILOT_PYTHON_ROOT"]))
        return
    data, lock = select(args.book, args.system, args.lane, device=args.device)
    house = args.wheelhouse or Path(sys.prefix) / "pilot-wheels"
    install(data, lock, args.part, house, args.report, shared=args.shared)


if __name__ == "__main__":
    main()
