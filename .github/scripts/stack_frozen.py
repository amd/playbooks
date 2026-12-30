# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Export the hosted inventories as draft inputs. They confer no release status."""

import argparse
import json
import platform
import re
import sys
from pathlib import Path

import stack_pilot as pilot

LOCK = pilot.ROOT / "stack/hosted-lock.json"
LANES = ("current", "candidate")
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


def select(book, system, lane, lock=None):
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
    return data, {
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


def bind(target, lock):
    source = pilot.git(
        "ls-tree",
        "-r",
        "HEAD",
        "--",
        *[".github/scripts/stack_" + k + ".py" for k in ("frozen", "resolve", "legacy", "replay")],
    )
    commands = [
        f"python ../../../../.github/scripts/stack_frozen.py install {target['book']} {target['os']} {lock['lane']} {part}"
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


def plan(lane):
    data, _ = select(pilot.BOOKS[0], "linux", lane)
    doc = pilot.plan(data)
    doc["lane"] = lane
    doc["targets"] = [
        bind(t, select(t["book"], t["os"], lane)[1])
        for t in doc["targets"]
        if lane == "current" or t["profile"] == "shared"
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
                house, stack_build.SOURCE, stack_build.SHA256, stack_build.ARCHIVE, stack_build.TOOLS
            )
            stack_build.check_wheel(house / stack_build.WHEEL)
        actual = stack_resolve.download(pins, house)
    if actual != lock["wheels"]:
        changed = sorted(k for k in pins if actual.get(k) != lock["wheels"][k])
        raise ValueError(f"Rebuilt or downloaded wheel changed: {changed}")


def install(data, lock, part, house, report):
    import stack_replay as replay

    if (
        sys.prefix == sys.base_prefix
        or sys.implementation.cache_tag != "cpython-312"
        or platform.python_version() != lock["python"]
        or platform.system().lower() != lock["os"]
    ):
        raise ValueError("Expected a clean venv with the recorded OS and Python version")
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
    stage = modes.add_parser("install")
    stage.add_argument("book", choices=pilot.BOOKS)
    stage.add_argument("system", choices=pilot.PLATFORMS)
    stage.add_argument("lane", choices=LANES)
    stage.add_argument("part", choices=("base", "extras"))
    stage.add_argument("--report", type=Path, required=True)
    stage.add_argument("--wheelhouse", type=Path, help="Reusable scratch directory for hosted replay checks")
    args = parser.parse_args()
    if args.action == "export":
        write_lock(export(args.root, args.run), args.out)
        return
    data, lock = select(args.book, args.system, args.lane)
    house = args.wheelhouse or Path(sys.prefix) / "pilot-wheels"
    install(data, lock, args.part, house, args.report)


if __name__ == "__main__":
    main()
