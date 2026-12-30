# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Summarize package checks separately from lab observations or a verified release."""

import argparse
import json
import os
import re
from pathlib import Path

import stack_evidence as evidence
import stack_pilot as pilot


def inventory(row, target):
    wheels = row["wheels"]
    if row["inputs"] != target["inputs"] or pilot.digest(wheels) != row["digest"]:
        raise ValueError("Unexpected commands or wheel set")
    if not all(isinstance(v, list) and len(v) == 2 for v in wheels.values()):
        raise ValueError("Malformed wheel record")
    versions = evidence.clean_map({k: v[0] for k, v in wheels.items()}, r"[0-9][A-Za-z0-9_.+!\-]*")
    evidence.clean_map({k: v[1] for k, v in wheels.items()}, "[0-9a-f]{64}")
    return versions


def check_isolated(doc, system, python, plan, data):
    book = pilot.BOOKS[2]
    (target,) = [t for t in plan["targets"] if t["book"] == book and t["os"] == system]
    versions = inventory(doc, target)
    profile = data["profiles"]["unsloth"]
    expected = {k: profile[k] for k in pilot.AMD}
    expected.update(
        {
            "rocm": profile["torch"].split("+rocm")[1],
            "rocm-bootstrap": profile["rocm_bootstrap"],
            "amd-torch-device-gfx11": profile["torch"],
            "amd-torch-device-gfx1151": profile["torch"],
            "amd-torchvision-device-gfx1151": profile["torchvision"],
        }
    )
    clean = doc["clean"]
    if (
        doc["commit"] != plan["commit"]
        or doc["book"] != book
        or doc["os"] != system
        or doc["python"] != python
        or doc["device_target"] != data["gfx"]
        or doc["gpu_tested"] is not False
        or doc["promoted"] is not False
        or doc["git"] != data["playbooks"][book]["packages"][0].split("@")[-1]
        or not expected.items() <= versions.items()
        or not {"unsloth", "unsloth-zoo", "transformers"} <= versions.keys()
        or clean["inherited"] != 0
        or clean["pip_check"] is not True
        or clean["inventory"] != "matched"
        or type(clean["cpu_tensor"]) is not bool
    ):
        raise ValueError("Wrong isolated profile, Git input, or package inventory")
    return {
        "inputs": doc["inputs"],
        "wheel_digest": doc["digest"],
        "git": doc["git"],
        "package_count": len(versions),
        "shared_count": 0,
        "cpu_tensor": clean["cpu_tensor"],
        "versions": {
            k: versions[k]
            for k in (*pilot.AMD, "rocm", "unsloth", "unsloth-zoo", "datasets", "transformers", "trl")
            if k in versions
        },
    }


def check_row(row, target, profile):
    wheels = row["wheels"]
    versions = inventory(row, target)
    expected = {k: profile[k] for k in pilot.AMD}
    expected.update({k: profile[v] for k, v in pilot.DEVICE_WHEELS.items()})
    expected.update({k: pilot.stack_build.VERSION for k in ("rocm", *pilot.SDK_WHEELS)})
    if not expected.items() <= versions.items() or "transformers" not in versions:
        raise ValueError("Unmatched or missing stack packages")
    clean, shared = row["clean"], row["shared"]
    if (
        any(
            t["inventory"] != "matched" or t["pip_check"] is not True or type(t["cpu_tensor"]) is not bool
            for t in (clean, shared)
        )
        or clean["cpu_tensor"] != shared["cpu_tensor"]
    ):
        raise ValueError("Missing or inconsistent hosted checks")
    if (
        clean["inherited"] != 0
        or not len(expected) <= shared["inherited"] < len(wheels)
        or not re.fullmatch("[a-f0-9]{64}", row["base_digest"])
        or row["base_bytes"] <= 0
    ):
        raise ValueError("Shared base was not exercised")
    return {
        "inputs": row["inputs"],
        "wheel_digest": row["digest"],
        "package_count": len(wheels),
        "base_digest": row["base_digest"],
        "shared_count": shared["inherited"],
        "base_bytes": row["base_bytes"],
        "cpu_tensor": clean["cpu_tensor"],
        "versions": {
            k: versions[k]
            for k in (*pilot.AMD, "rocm", "transformers", "fsspec", "trl", "datasets")
            if k in versions
        },
    }


def summarize(preview, inventories, isolated):
    current = pilot.plan()
    data = pilot.intent()
    original = data["profiles"]["shared"]
    data["profiles"]["shared"] = preview["shared"]
    proposed = pilot.plan(data)
    if (
        preview.get("source") != current["commit"]
        or preview["abi"] != "cp312"
        or preview["current"] != current["intent"]
        or preview["proposed"] != proposed["intent"]
    ):
        raise ValueError("Wrong source or manifest")
    lanes = {"current": (current, original)}
    if proposed["intent"] != current["intent"]:
        lanes["candidate"] = (proposed, preview["shared"])
    if sorted(i["os"] for i in inventories) != list(pilot.PLATFORMS):
        raise ValueError("Expected exactly one inventory per OS")
    if sorted(i["os"] for i in isolated) != list(pilot.PLATFORMS):
        raise ValueError("Expected one isolated inventory per OS")
    entries = []
    for inv in sorted(inventories, key=lambda i: i["os"]):
        system = inv["os"]
        if (
            inv["commit"] != current["commit"]
            or inv["device_target"] != "gfx1151"
            or inv["gpu_tested"] is not False
            or inv["promoted"] is not False
            or set(inv["trials"]) != set(lanes)
            or not re.fullmatch(r"3\.12\.\d+", inv["python"])
        ):
            raise ValueError("Wrong trial selection, Python or target")
        bases = {}
        for book in pilot.BOOKS:
            entry = {
                "book": book,
                "os": system,
                "python": inv["python"],
                "locale": "",
                "gpu": "untested",
                "trials": {},
            }
            entries.append(entry)
            entry["status"] = "hosted_packages_only"
            if book == pilot.BOOKS[2]:
                (doc,) = [i for i in isolated if i["os"] == system]
                entry["trials"]["isolated"] = check_isolated(doc, system, inv["python"], current, data)
                continue
            for lane, (plan, profile) in lanes.items():
                rows = inv["trials"][lane]
                if set(rows) != set(pilot.BOOKS[:2]):
                    raise ValueError("Unexpected consumer set")
                (target,) = [t for t in plan["targets"] if (t["book"], t["os"]) == (book, system)]
                row = rows[book]
                summary = check_row(row, target, profile)
                entry["trials"][lane] = summary
                core = {
                    k: v for k, v in row["wheels"].items() if k in pilot.AMD_WHEELS or k in ("rocm", "fsspec")
                }
                signature = (summary["base_digest"], summary["shared_count"], summary["base_bytes"], core)
                if bases.setdefault(lane, signature) != signature:
                    raise ValueError("Base differs across consumers")
                if lane == "candidate":
                    prior = inv["trials"]["current"][book]["wheels"]
                    changed = sorted(
                        k for k in prior.keys() | row["wheels"].keys() if prior.get(k) != row["wheels"].get(k)
                    )
                    if not changed or not set(changed) <= set(pilot.AMD_WHEELS):
                        raise ValueError("Unrelated dependency changed or no candidate was exercised")
                    entry["changed_packages"] = changed
    return {
        "schema": 1,
        "source": current["commit"],
        "target": "halo",
        "entries": entries,
        "known_good": None,
        "promoted": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    (preview,) = args.directory.rglob("candidate.json")
    docs = [json.loads(p.read_text(encoding="utf-8")) for p in args.directory.rglob("inventory.json")]
    isolated = [json.loads(p.read_text(encoding="utf-8")) for p in args.directory.rglob("isolated.json")]
    result = summarize(json.loads(preview.read_text(encoding="utf-8")), docs, isolated)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as f:
            print(
                "### Hosted package checks\n\nHalo GPU workloads remain untested. No known-good release.\n",
                file=f,
            )
            print("| Playbook | OS | Trial | PyTorch | Packages | Shared | CPU tensor |", file=f)
            print("|---|---|---|---|---|---|---|", file=f)
            for row in result["entries"]:
                prefix = f"| {row['book']} | {row['os']} |"
                if not row["trials"]:
                    print(prefix, "isolated | - | - | - | untested |", file=f)
                for lane, t in row["trials"].items():
                    state = "pass" if t["cpu_tensor"] else "failed"
                    print(
                        prefix,
                        f"{lane} | {t['versions']['torch']} | {t['package_count']} | {t['shared_count']} | {state} |",
                        file=f,
                    )


if __name__ == "__main__":
    main()
