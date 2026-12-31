# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""One manual English suite. Only the two locked PyTorch workloads share packages."""

import json
import os
from pathlib import Path

import stack_frozen as frozen
import stack_pilot as pilot
import stack_report

PAIR = pilot.BOOKS[:2]


def shared(device, book):
    return device in pilot.TARGETS and book in PAIR


def index(batches):
    result = {}
    for batch in batches:
        key = batch["arch"], batch["platform"]
        books = batch["playbooks"]
        if (
            key in result or not books or batch.get("covered") or batch.get("locale")
            or len(books) != len(set(books))
            or (key[0] in pilot.TARGETS and not set(PAIR) <= set(books))
        ):
            raise ValueError("Ambiguous suite batch or missing PyTorch consumer")
        result[key] = batch
    required = {(device, system) for device in pilot.TARGETS for system in pilot.PLATFORMS}
    if set(result) != required | {("halo_box", "windows")}:
        raise ValueError("Expected every supported shared pair and the Windows Zenith batch")
    return result


def plan(batches):
    import orchestrai_matrix as matrix

    actual = index(batches)
    # Compare against repository eligibility independently of fleet tag availability.
    cfg = matrix.load_config(pilot.ROOT / ".github/orchestrai-config.yml")
    cfg["device_to_tags"] = {d: [d] for d in cfg["device_families"]}
    books = sorted(p.name for category in ("core", "supplemental")
                   for p in (pilot.ROOT / "playbooks" / category).iterdir() if p.is_dir())
    _, expected = matrix.build(books, cfg, root=pilot.ROOT)
    if set(expected) != {b["batch_id"] for b in batches}:
        raise ValueError("Incomplete hardware matrix")
    for key, batch in actual.items():
        wanted = expected[batch["batch_id"]]
        if key != (wanted["arch"], wanted["platform"]) or sorted(batch["playbooks"]) != sorted(wanted["playbooks"]):
            raise ValueError("Suite does not match eligible English targets")
    plans = [frozen.plan("current", "shared", device) for device in pilot.TARGETS]
    return {
        "schema": 1, "commit": pilot.git("rev-parse", "HEAD"), "batches": batches,
        "targets": [t for doc in plans for t in doc["targets"]],
    }


def select_batch(batches):
    """The serial matrix job can submit only its own one-machine batch."""
    key = os.environ["STACK_BATCH_ID"]
    if (
        os.environ.get("GITHUB_REPOSITORY") != pilot.REPO
        or os.environ.get("GITHUB_REF") != "refs/heads/saman/stack-pilot"
        or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
        or os.environ.get("GITHUB_SHA") != pilot.git("rev-parse", "HEAD")
        or os.environ.get("ORCHESTRAI_PLAYBOOK_SHA") != os.environ["GITHUB_SHA"]
        or os.environ.get("MACHINES_PER_HW_GROUP") != "1"
        or os.environ.get("STACK_SET") != "current" or os.environ.get("STACK_LAYOUT") != "shared"
        or os.environ.get("ORCHESTRAI_REPORTING") != "api" or os.environ.get("ORCHESTRAI_RETRY")
    ):
        raise ValueError("Invalid suite dispatch")
    return {key: batches[key]}


def report(batches, root):
    expected = index(batches)
    received = {}
    for path in root.rglob("batch.json"):
        rows = frozen.read(path)
        if not rows:
            continue
        key = rows[0]["arch"], rows[0]["platform"]
        if key in received or key not in expected or any(
            (r["arch"], r["platform"]) != key or r.get("locale") or r.get("covered_by")
            or r["batch_id"] != expected[key]["batch_id"] for r in rows
        ):
            raise ValueError("Foreign or duplicated batch")
        by_book = {r["playbook"]: r for r in rows}
        if len(by_book) != len(rows) or by_book.keys() - set(expected[key]["playbooks"]):
            raise ValueError("Foreign or duplicated workload")
        received[key] = path.parent, by_book

    entries = []
    for (device, system), batch in expected.items():
        directory, rows = received.get((device, system), (None, {}))
        proofs = {}
        if device in pilot.TARGETS and directory:
            doc = frozen.plan("current", "shared", device)
            if doc["commit"] != os.environ["GITHUB_SHA"]:
                raise ValueError("Collector source changed")
            result = stack_report.report(doc, PAIR, system, pilot.dispatch_id(), directory, batch=batch)
            proofs = {entry["playbook"]: entry for entry in result["entries"]}
        for book in batch["playbooks"]:
            row = rows.get(book, {})
            is_shared = shared(device, book)
            entry = {
                "playbook": book, "device": device, "os": system,
                "layout": "shared" if is_shared else "guide",
                "outcome": row.get("outcome", "MISSING"),
                "status": "unverified" if is_shared else "native_only",
            }
            entry.update(proofs.get(book, {}))
            entries.append(entry)
    return {"schema": 1, "source": os.environ["GITHUB_SHA"], "entries": entries, "promoted": False}


def main():
    doc = report(json.loads(os.environ["EXPECTED_BATCHES"]), Path("batch-results"))
    Path("stack-report.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    entries = doc["entries"]
    paired = [e for e in entries if e["layout"] == "shared"]
    passed = sum(e["outcome"] == "PASSED" for e in entries)
    verified = sum(e["status"] == "observed_pass" for e in paired)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
        print(f"### English suite\n\n{passed}/{len(entries)} native passes. "
              f"{verified}/{len(paired)} shared GPU observations verified.\n", file=out)
        print("| Device | OS | Playbook | Base | Status |\n|---|---|---|---|---|", file=out)
        for e in paired:
            action = e.get("shared", {}).get("action", "unknown")
            print(f"| {e['device']} | {e['os']} | {e['playbook']} | {action} | {e['status']} |", file=out)
    if verified != len(paired) or passed != len(entries):
        raise SystemExit("Suite failures or missing observations. Nothing promoted.")


if __name__ == "__main__":
    main()
