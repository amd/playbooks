# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""One verified site-packages tree per compatible stack on a trusted Linux runner."""

import json
import os
import re
import stat
import tempfile
import uuid
from pathlib import Path

import stack_frozen as frozen
import stack_install
import stack_pilot as pilot
import stack_replay as replay


def base_wheels(lock):
    return {name: lock["wheels"][name] for name in lock["base"]}


def base_key(lock):
    if lock["os"] != "linux" or lock["book"] not in pilot.BOOKS[:2]:
        raise ValueError("Only the two Linux PyTorch playbooks may share a base")
    # Omit the consumer, Git SHA and application pins. Changing any base wheel
    # or the interpreter creates a different entry, never an in-place update.
    return pilot.digest([
        "halo-linux-x86_64-gfx1151-v1", frozen.LINUX_SHA256, lock["python"], lock["pip"], base_wheels(lock)
    ])


def cache_root():
    root = Path.home() / ".cache" / "amd-playbooks-halo"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError("Expected a private pilot cache")
    return root.resolve(strict=True)


def content(base):
    files = stack_install.fingerprint(base)
    return pilot.digest({p.as_posix(): sha.hex() for p, sha in files.items()})


def check_entry(entry, lock):
    base = entry / "packages"
    path = entry / "receipt.json"
    if any(p.is_symlink() or p.stat().st_mode & 0o222 for p in (entry, path, base)):
        raise ValueError("Unsealed base")
    if any(p.is_symlink() or p.stat().st_mode & 0o222 for p in base.rglob("*")):
        raise ValueError("Writable file or link in shared base")
    receipt = frozen.read(path)
    if (
        receipt["key"] != base_key(lock)
        or receipt["hashes"] != {n: w[1] for n, w in base_wheels(lock).items()}
        or not re.fullmatch("[a-f0-9]{32}", receipt["instance"])
        or receipt["content"] != content(base)
    ):
        raise ValueError("Base receipt or files changed")
    return receipt


def publish(root, env, data, lock):
    """Serialize publication. No partial install is ever visible to a consumer."""
    import fcntl
    import stack_runtime

    key = base_key(lock)
    entry = root / key
    with (root / (key + ".lock")).open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if entry.exists() or entry.is_symlink():
            return check_entry(entry, lock), "reused"
        # A sealed directory cannot change parents on Linux (its ".." would change).
        with tempfile.TemporaryDirectory(dir=root) as tmp, tempfile.TemporaryDirectory(dir=root) as staging:
            stage = Path(staging)
            base = stage / "packages"
            house = Path(tmp) / "wheels"
            house.mkdir()
            report = Path(tmp) / "pip.json"
            wheels = base_wheels(lock)
            frozen.prepare(data, {**lock, "wheels": wheels}, house)
            replay.install(env, wheels, house, target=base, report=report)
            hashes = stack_runtime.wheel_hashes([report], {k: w[0] for k, w in wheels.items()})
            if hashes != {k: w[1] for k, w in wheels.items()}:
                raise ValueError("Base install differs from its wheel lock")
            receipt = {
                "key": key, "instance": uuid.uuid4().hex, "content": content(base), "hashes": hashes,
            }
            (stage / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            for p in [*stage.rglob("*"), stage]:
                p.chmod(stat.S_IMODE(p.stat().st_mode) & ~0o222)
            stage.rename(entry)
            return receipt, "installed"


def attach(env, base):
    purelib = Path(replay.run(env, "-c", "import sysconfig;print(sysconfig.get_path('purelib'))").decode().strip())
    if not purelib.resolve().is_relative_to(env.resolve()):
        raise ValueError("Expected the app's own site-packages")
    # Process the ROCm bootstrap .pth as well. Avoid writing bytecode into
    # the sealed tree even on lab images that run as root.
    with (purelib / "pilot.pth").open("x", encoding="ascii") as f:
        f.write(f"import sys, site; sys.dont_write_bytecode = True; site.addsitedir({str(base)!a})\n")


def inventory(output, lock):
    packages, inherited = json.loads(output)
    if (
        packages != {**{k: w[0] for k, w in lock["wheels"].items()}, "pip": lock["pip"]}
        or sorted(inherited) != lock["base"]
    ):
        raise ValueError("Wrong app inventory or shared package origins")


def install(env, data, lock, part, house, report):
    import stack_resolve

    key = base_key(lock)
    root = cache_root()
    base = root / key / "packages"
    if part == "base":
        receipt, action = publish(root, env, data, lock)
        attach(env, base)
        with (env / "pilot-app-id").open("x", encoding="ascii") as f:
            f.write(uuid.uuid4().hex)
        report.write_text(json.dumps({"receipt": receipt, "action": action}), encoding="utf-8")
        print(f"Shared Halo base {key[:12]} {action} ({len(lock['base'])} packages)")
    else:
        extras = {n: w for n, w in lock["wheels"].items() if n not in lock["base"]}
        house.mkdir()
        if stack_resolve.download({n: w[0] for n, w in extras.items()}, house) != extras:
            raise ValueError("Application wheels differ from the lock")
        replay.install(env, extras, house, report=report)
        inventory(replay.run(env, "-c", stack_install.INVENTORY, str(base)), lock)
        print(f"Verified {len(lock['base'])} shared and {len(extras)} app packages")


def verify_proof(proof, lock):
    if (
        not isinstance(proof, dict)
        or set(proof) != {"key", "instance", "content", "action", "inherited", "app"}
        or proof["key"] != base_key(lock)
        or proof["action"] not in ("installed", "reused")
        or proof["inherited"] != len(lock["base"])
        or not re.fullmatch("[a-f0-9]{64}", proof["content"])
        or not all(re.fullmatch("[a-f0-9]{32}", proof[k]) for k in ("app", "instance"))
    ):
        raise ValueError("Invalid shared base evidence")
    return proof


def finish(env, lock, report, probe):
    key = base_key(lock)
    entry = cache_root() / key
    base = entry / "packages"
    saved = frozen.read(report)
    receipt = check_entry(entry, lock)
    if receipt != saved["receipt"]:
        raise ValueError("Base changed during the workload")
    inventory(probe("-c", stack_install.INVENTORY, str(base)), lock)
    app = (env / "pilot-app-id").read_text(encoding="ascii")
    proof = verify_proof({
        "key": key, "instance": receipt["instance"], "content": receipt["content"],
        "action": saved["action"], "inherited": len(lock["base"]), "app": app,
    }, lock)
    return base, receipt["hashes"], proof
