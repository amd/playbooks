# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Halo pilot. Resolve the same README test selection on controller and DUT."""

import argparse
import contextlib
import dataclasses
import hashlib
import io
import json
import os
import re
import subprocess
from pathlib import Path

import stack_build
from stack_devices import TARGETS

ROOT = Path(__file__).resolve().parents[2]
REPO = "amd/playbooks"
SOURCE = "https://github.com/" + REPO
BOOKS = ("pytorch-rocm-llms", "pytorch-finetuning", "unsloth-llms-finetuning")
PLATFORMS = ("linux", "windows")
AMD = ("torch", "torchvision", "torchaudio")
DEVICE_WHEELS = {
    "amd-torch-device-gfx1151": "torch",
    "amd-torch-device-gfx115x": "torch",
    "amd-torchvision-device-gfx1151": "torchvision",
}
SDK_WHEELS = ("rocm-sdk-core", "rocm-sdk-libraries", "rocm-sdk-device-gfx1151")
AMD_WHEELS = (*AMD, *DEVICE_WHEELS, *SDK_WHEELS, "rocm-bootstrap", "triton")
MANIFEST = ROOT / "stack/pilot.json"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], encoding="utf-8").strip()


def intent():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if (
        data["schema"] != 1
        or data["device"] != "halo"
        or data["gfx"] != "gfx1151"
        or data["locale"]
        or sorted(data["playbooks"]) != sorted(BOOKS)
        or data["platforms"] != list(PLATFORMS)
    ):
        raise ValueError("Unexpected pilot scope")
    return data


def commands(data, book, platform):
    item = data["playbooks"][book]
    profile = data["profiles"][item["profile"]]
    versions = [profile[k] for k in AMD]
    if (
        not all(re.fullmatch(r"[0-9.]+\+rocm[0-9.]+", v) for v in versions)
        or len({v.split("+")[1] for v in versions}) != 1
    ):
        raise ValueError("Expected a matched ROCm wheel group")
    index = profile["index"]
    if index not in (
        "https://stable.repo.amd.com/rocm/whl-next/",
        "https://repo.amd.com/rocm/whl-multi-arch/",
    ):
        raise ValueError("Invalid source")
    extra = "[device-" + data["gfx"] + "]"
    wheels = [k + (extra if k != "torchaudio" else "") + "==" + profile[k] for k in AMD]
    if item["profile"] == "unsloth":
        wheels.append("rocm-bootstrap==" + profile["rocm_bootstrap"])
    steps = []
    if profile["bootstrap"]:
        steps.append(("bootstrap", "https://pypi.org/simple", profile["bootstrap"]))
    steps.append(("pytorch", index, wheels))
    steps.append(("extras", "https://pypi.org/simple", item["packages"] + item.get(platform, [])))
    for _, _, specs in steps:
        for spec in specs:
            if not (
                re.fullmatch(r"[a-zA-Z0-9_.-]+(?:\[[a-z0-9,-]+\])?[a-z0-9+.,=<>!]*", spec)
                or re.fullmatch(
                    r"unsloth\[amd\] @ git\+https://github.com/unslothai/unsloth\.git@[a-f0-9]{40}", spec
                )
            ):
                raise ValueError("Invalid package or unpinned VCS input")
    return steps


def render(data, book, platform, tests):
    item = data["playbooks"][book]
    # Linux and Windows provisioning extend timeouts with a global README rewrite.
    # It also changes Python inside the three training blocks. Restore only
    # the original committed code before hashing AND executing it. The outer
    # step budgets can still be longer on the machine.
    if book == "pytorch-finetuning" and platform in PLATFORMS:
        training = {"quick-train-lora", "quick-train-qlora", "quick-train-full-finetuning"}
        for test in tests:
            if test.id in training and "], timeout=1200)" in test.code:
                original = test.code.replace("], timeout=1200)", "], timeout=600)")
                if original in git("show", f"HEAD:playbooks/supplemental/{book}/README.md"):
                    test.code = original
    ids = [t.id for t in tests]
    for key in ("create-venv", "install-pytorch", "install-deps"):
        if ids.count(key) != 1:
            raise ValueError(f"Expected one {key} in {book}/{platform}")
    create, base, extras = [ids.index(k) for k in ("create-venv", "install-pytorch", "install-deps")]
    if not create < base < extras or "system-site-packages" in tests[create].code:
        raise ValueError("Pilot requires a fresh, isolated venv")
    venv = item["venv"]
    if not re.fullmatch(r"[a-z0-9-]+", venv) or ("-m venv " + venv) not in tests[create].code:
        raise ValueError("Unexpected venv")
    for i in (base, extras):
        if not tests[i].setup or venv not in tests[i].setup or tests[i].workdir:
            raise ValueError("Wrong installer interpreter")
    steps = commands(data, book, platform)

    def line(step):
        _, index, reqs = step
        return (
            "python -m pip install --index-url " + index + " " + " ".join('"' + spec + '"' for spec in reqs)
        )

    base_lines = [line(s) for s in steps[:-1]]
    if item["profile"] == "shared":
        if not data["profiles"]["shared"]["torch"].endswith("+rocm" + stack_build.VERSION):
            raise ValueError("The shared stack needs a matching, hash-pinned ROCm source build")
        dest = venv + "/pilot-wheels"
        base_lines.insert(0, "python ../../../../.github/scripts/stack_build.py --out " + dest)
        base_lines[-1] += f' "{dest}/{stack_build.WHEEL}"'
    tests[base].code = "\n".join(base_lines)
    tests[extras].code = line(steps[-1])
    return tests


def describe(data, book, platform, tests, path):
    if platform not in PLATFORMS or book not in BOOKS:
        raise ValueError("Outside pilot scope")
    item = data["playbooks"][book]
    # Provisioning may extend timeouts. The executable steps must still match.
    payload = [
        {k: v for k, v in dataclasses.asdict(t).items() if k not in ("line_number", "timeout", "hidden")}
        for t in tests
    ]
    files = [
        str(path.relative_to(ROOT) / "assets").replace("\\", "/"),
        str(path.relative_to(ROOT) / "playbook.json").replace("\\", "/"),
        "playbooks/dependencies/assets",
        ".github/scripts/run_playbook_tests.py",
        ".github/scripts/stack_pilot.py",
        ".github/scripts/stack_runtime.py",
        ".github/scripts/stack_probe.py",
        ".github/scripts/stack_build.py",
        ".github/scripts/stack_evidence.py",
        ".github/orchestrai-config.yml",
    ]
    source = git("ls-tree", "-r", "HEAD", "--", *files)
    return {
        "book": book,
        "os": platform,
        "device": data["device"],
        "locale": data["locale"],
        "profile": item["profile"],
        "inputs": digest([payload, source, item, data["profiles"][item["profile"]]]),
        "steps": [t.id for t in tests],
        "commands": [t.code for t in tests if t.id in ("install-pytorch", "install-deps")],
    }


def plan(data=None):
    import run_playbook_tests as runner

    if data is None:
        data = intent()
    rows = []
    for book in (BOOKS if data["device"] == "halo" else BOOKS[:2]):
        path = runner.find_playbook_path(book, ROOT)
        metadata = json.loads((path / "playbook.json").read_text(encoding="utf-8"))
        for platform in PLATFORMS:
            if platform not in metadata["tested_platforms"].get(data["device"], []):
                raise ValueError(f"Pilot lost target {book}/{platform}")
            with contextlib.redirect_stdout(io.StringIO()):
                tests = runner.extract_tests(path / "README.md", platform, data["device"], repo_root=ROOT)
            render(data, book, platform, tests)
            rows.append(describe(data, book, platform, tests, path))
    return {
        "schema": 1,
        "repository": REPO,
        "commit": git("rev-parse", "HEAD"),
        "intent": digest(data),
        "targets": rows,
    }


def check_dispatch():
    if (
        os.environ.get("GITHUB_REPOSITORY") != REPO
        or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
    ):
        raise ValueError("Only manual dispatch on the source repository is supported")
    if os.environ.get("GITHUB_SHA") != git("rev-parse", "HEAD"):
        raise ValueError("Source mismatch")
    layout = os.environ.get("STACK_LAYOUT", "clean")
    mode = os.environ.get("PILOT_MODE")
    if mode == "suite":
        if (
            layout != "shared" or os.environ.get("STACK_SET") != "current"
            or os.environ.get("GITHUB_REF") != "refs/heads/saman/stack-pilot"
            or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
            or os.environ.get("PLAYBOOK_INPUT") or os.environ.get("LOCALE") or os.environ.get("DEVICES")
            or os.environ.get("PLATFORMS") != "all" or os.environ.get("MACHINES") != "1"
            or os.environ.get("REPORTING") != "api" or os.environ.get("WINDOWS_DRIVER") != "public"
            or os.environ.get("PLAYBOOK_REF_INPUT") != os.environ["GITHUB_SHA"]
        ):
            raise ValueError("Suite requires one manual all-target dispatch at this commit with shared current pins")
        return
    if layout not in ("clean", "shared") or (layout == "shared" and (
        os.environ.get("PILOT_MODE") != "record"
        or os.environ.get("GITHUB_REF") != "refs/heads/saman/stack-pilot"
        or os.environ.get("DEVICES") not in TARGETS
        or not set(os.environ.get("PLAYBOOK_INPUT", "").split(",")) <= set(BOOKS[:2])
    )):
        raise ValueError("Shared installs require a supported PyTorch target on the trusted branch")
    if os.environ.get("PILOT_MODE") == "record":
        if os.environ.get("PLAYBOOK_REF_INPUT", "main") not in ("", "main", os.environ["GITHUB_SHA"]):
            raise ValueError("Record mode always tests the workflow commit")
        books = os.environ.get("PLAYBOOK_INPUT", "").split(",")
        if (
            not set(books) <= set(BOOKS)
            or len(books) != len(set(books))
            or (layout == "clean" and os.environ.get("DEVICES") != "halo")
            or os.environ.get("PLATFORMS") not in PLATFORMS
            or os.environ.get("LOCALE")
            or os.environ.get("MACHINES", "1") != "1"
        ):
            raise ValueError("Use explicit pilot IDs, one supported device, one OS, English and one machine")


def validate_scope(batches):
    requested = os.environ["PLAYBOOK_INPUT"].split(",")
    if len(batches) != 1:
        raise ValueError("Pilot requires exactly one eligible batch")
    batch = batches[0]
    if (
        batch["platform"] != os.environ["PLATFORMS"]
        or batch["arch"] != os.environ.get("DEVICES", "halo")
        or batch.get("covered")
        or sorted(batch["playbooks"]) != sorted(requested)
    ):
        raise ValueError("Dispatched targets differ from the requested pilot scope")


def dispatch_id():
    prefix = f"stack-pilot/record/{os.environ['GITHUB_RUN_ID']}/{os.environ['GITHUB_RUN_ATTEMPT']}"
    layout = "/shared" if os.environ.get("STACK_LAYOUT") == "shared" else ""
    return f"{prefix}{layout}/{os.environ['STACK_SET']}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dispatch", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.dispatch:
        check_dispatch()
        if os.environ.get("PILOT_MODE") == "record":
            validate_scope(json.loads(os.environ["PILOT_BATCHES"]))
    if args.dispatch and os.environ.get("PILOT_MODE") == "record":
        import stack_frozen

        doc = stack_frozen.plan(os.environ["STACK_SET"], os.environ.get("STACK_LAYOUT", "clean"), os.environ["DEVICES"])
        if not set(os.environ["PLAYBOOK_INPUT"].split(",")) <= {t["book"] for t in doc["targets"]}:
            raise ValueError("Requested playbook does not have a lock for this lane")
    elif args.dispatch and os.environ.get("PILOT_MODE") == "suite":
        import stack_suite

        doc = stack_suite.plan(json.loads(os.environ["PILOT_BATCHES"]))
    else:
        doc = plan()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    for target in doc["targets"]:
        print(target["book"], target["os"], target["inputs"][:12], len(target["steps"]), "planned steps")
