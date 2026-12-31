# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Cross-check the requested pilot entries against downloaded batch artifacts."""

import json
import os
from pathlib import Path

import stack_evidence as evidence
import stack_pilot as pilot


def report(plan, requested, platform, dispatch, root, *, batch=None):
    targets = {t["book"]: t for t in plan["targets"] if t["os"] == platform and t["book"] in requested}
    if not requested or len(targets) != len(requested) or set(targets) != set(requested):
        raise ValueError("Empty, unknown or duplicated pilot selection")
    files = list(root.rglob("batch.json"))
    if len(files) > 1:
        raise ValueError("More than one pilot batch artifact")
    rows = json.loads(files[0].read_text(encoding="utf-8")) if files else []
    if batch is not None:
        if any(r["batch_id"] != batch["batch_id"] or r["playbook"] not in batch["playbooks"] for r in rows):
            raise ValueError("Unexpected result in suite batch")
        rows = [row for row in rows if row["playbook"] in targets]
    received = [r["playbook"] for r in rows]
    if len(set(received)) != len(rows) or set(received) - set(targets):
        raise ValueError("Extra or duplicated playbook result")
    for missing in sorted(set(targets) - set(received)):
        rows.append({"playbook": missing, "arch": targets[missing]["device"], "platform": platform, "outcome": "MISSING"})
    entries = []
    executions = set()
    runs = set()
    for row in rows:
        key = row["playbook"]
        if row["arch"] != targets[key]["device"] or row["platform"] != platform or row.get("locale") or row.get("covered_by"):
            raise ValueError("Result did not execute on the intended target")
        path = files[0].parent / key / "bom.json" if files else None
        entry = {
            "playbook": key,
            "device": targets[key]["device"],
            "os": platform,
            "locale": "",
            "inputs": targets[key]["inputs"],
            "status": "unverified",
            "lock": targets[key].get("lock"),
        }
        if row["outcome"] == "MISSING":
            entry["reason"] = "missing_result"
        elif path and path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            verified = evidence.validate(raw, plan, targets[key], dispatch)
            execution = raw["run_id"], raw["execution_id"]
            if (
                execution in executions
                or not all(execution)
                or type(raw["attempt"]) is not int
                or raw["attempt"] < 1
            ):
                raise ValueError("Missing or reused execution")
            executions.add(execution)
            runs.add(raw["run_id"])
            if "shared" in verified:
                entry["shared"] = verified["shared"]
            entry["failed_steps"] = [step for step, status in verified["steps"] if status == "fail"]
            runtime = verified["runtime"]
            if runtime:
                packages = runtime["packages"]
                entry.update(
                    gpu_ok=runtime["gpu_ok"],
                    python=runtime["python"],
                    hip=runtime["hip"],
                    driver=runtime["driver"],
                    gfx=runtime["gfx"],
                    versions={
                        k: packages[k]
                        for k in (*pilot.AMD, "transformers", "unsloth", "unsloth-zoo", "fsspec")
                        if k in packages
                    },
                )
            if (
                verified["verified"]
                and raw["native_pass"] is True
                and raw["flaky"] is False
                and row["outcome"] == "PASSED"
                and row.get("stack_verified") is True
                and row.get("flaky") is False
                and row.get("attempt") == 1
                and raw["attempt"] == 1
            ):
                entry["status"] = "observed_pass"
        entries.append(entry)
    if plan.get("layout") == "shared" and len(entries) > 1:
        proofs = [e["shared"] for e in entries if "shared" in e]
        if not confirmed_reuse(proofs, len(entries), runs):
            for entry in entries:
                entry.update(status="unverified", reason="shared_reuse_unproven")
    return {
        "schema": 1,
        "layout": plan.get("layout", "clean"),
        "source": plan["commit"],
        "intent": plan["intent"],
        "dispatch": dispatch,
        "lane": plan.get("lane"),
        "entries": entries,
        "promoted": False,
    }


def confirmed_reuse(proofs, count, runs):
    # A warm machine can have two hits. Two cold installs never prove reuse.
    return (
        len(runs) == 1
        and len(proofs) == count
        and len({(p["key"], p["instance"], p["content"]) for p in proofs}) == 1
        and len({p["app"] for p in proofs}) == count
        and sum(p["action"] == "installed" for p in proofs) <= 1
    )


def main():
    import stack_frozen

    plan = stack_frozen.plan(os.environ["STACK_SET"], os.environ.get("STACK_LAYOUT", "clean"), os.environ["DEVICES"])
    if os.environ["GITHUB_SHA"] != plan["commit"]:
        raise ValueError("Collector source changed")
    result = report(
        plan,
        os.environ["PLAYBOOK_INPUT"].split(","),
        os.environ["PLATFORMS"],
        pilot.dispatch_id(),
        Path("batch-results"),
    )
    Path("stack-report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as f:
        print("### PyTorch pilot observations\n", file=f)
        print("| Playbook | OS | Status | Base | PyTorch | HIP | Transformers |", file=f)
        print("|---|---|---|---|---|---|---|", file=f)
        for entry in result["entries"]:
            versions = entry.get("versions", {})
            print(
                "| "
                + " | ".join(
                    [
                        entry["playbook"],
                        entry["os"],
                        entry["status"],
                        entry.get("shared", {}).get("action", "unverified" if result["layout"] == "shared" else "clean"),
                        versions.get("torch", "—"),
                        entry.get("hip", "—"),
                        versions.get("transformers", "—"),
                    ]
                )
                + " |",
                file=f,
            )
    if any(entry["status"] != "observed_pass" for entry in result["entries"]):
        raise SystemExit("Pilot evidence incomplete. No version was promoted.")


if __name__ == "__main__":
    main()
