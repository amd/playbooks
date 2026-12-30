# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Read-only decisions for a future trusted controller. No scheduling or write token."""

import stack_evidence as evidence
import stack_pilot as pilot
import stack_replay as replay


def key(row):
    return row["book"], row["os"], row["device"], row["locale"]


def decide(lane, target, baseline, resolved=None, previous=None, *, provision=None, recheck=False):
    """Baseline and previous results must come from a trusted release store."""
    if lane not in ("nightly", "weekly", "pr"):
        raise ValueError("Unknown lane")
    if not baseline or key(target) != key(baseline):
        return "needs_baseline"
    if lane == "weekly":
        return "replay"
    if lane == "pr":
        return "replay" if target["inputs"] == baseline["inputs"] else "check_proposed_lock"
    if (
        not resolved
        or not provision
        or key(resolved) != key(target)
        or resolved["inputs"] != target["inputs"]
    ):
        return "needs_resolution"
    fingerprint = identity(resolved, provision)
    if previous and previous["fingerprint"] == fingerprint:
        if previous["status"] == "passed":
            return "skip"
        if previous["status"] == "blocked" and not recheck:
            return "hold"
    return "candidate"


def identity(lock, provision):
    # Unrelated commits leave the executable fingerprint unchanged.
    return pilot.digest([{k: v for k, v in lock.items() if k != "source"}, provision])


def diagnose(candidate, control, expected_candidate, expected_control):
    """Compare only a fresh matched pair. Host and workspace IDs come from the trusted scheduler."""
    if not control or expected_candidate == expected_control:
        return "inconclusive"
    for name in ("target", "host", "image", "driver", "python", "workload"):
        if not candidate.get(name) or candidate[name] != control.get(name):
            return "inconclusive"
    for name in ("run", "workspace"):
        if not candidate.get(name) or not control.get(name) or candidate[name] == control[name]:
            return "inconclusive"
    for observation, digest in ((candidate, expected_candidate), (control, expected_control)):
        if (
            not digest
            or observation.get("lock") != digest
            or observation.get("clean") is not True
            or observation.get("flaky") is not False
            or observation.get("complete") is not True
        ):
            return "inconclusive"
    if candidate["status"] != "failed":
        return "inconclusive"
    return {"passed": "candidate_suspect", "failed": "baseline_failed"}.get(control["status"], "inconclusive")


def check_shared(plan, proposed, observations, dispatches):
    """Recompute exact coverage and compare against the pre-test proposal and clean replay.

    This is a necessary check only. Artifact provenance, proposed tree and release
    authorization must be checked separately in a trusted workflow.
    """
    import stack_frozen

    if plan.get("lane") != "candidate" or plan != stack_frozen.plan("candidate"):
        raise ValueError("Expected the complete candidate plan at the tested checkout")
    expected = {key(t) for t in plan["targets"] if t["profile"] == "shared"}
    scope = {(b, os, "halo", "") for b in pilot.BOOKS[:2] for os in pilot.PLATFORMS}
    if (
        expected != scope
        or set(proposed) != scope
        or set(observations) != scope
        or len(plan["targets"]) != len({key(t) for t in plan["targets"]})
    ):
        raise ValueError("Incomplete shared profile coverage")
    seen = set()
    bases = {}
    for k in sorted(expected):
        row = observations[k]
        bom = row["bom"]
        execution = bom["run_id"], bom["execution_id"]
        if execution in seen or key(bom) != k:
            raise ValueError("Unexpected or reused execution")
        seen.add(execution)
        lock = replay.draft(bom, plan, dispatches[k])
        if (
            lock != proposed[k]
            or row["replay"]["draft"] != lock
            or row["replay"]["digest"] != pilot.digest(lock)
        ):
            raise ValueError("Candidate, observation and replay differ")
        if evidence.project(row["replay"]["replayed"]) != evidence.project(bom["runtime"]):
            raise ValueError("Clean replay environment differs")
        base = {
            name: v
            for name, v in lock["wheels"].items()
            if name in pilot.AMD_WHEELS or name.startswith("rocm") or name == "fsspec"
        }
        signature = (lock["python"], lock["abi"], base)
        if bases.setdefault(k[1], signature) != signature:
            raise ValueError("Consumers used different base wheels")
    return {"coverage": "complete", "promoted": False}
