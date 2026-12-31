# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Bounded job evidence transport. Keep raw installation reports on the DUT."""

import base64
import hashlib
import json
import os
import re
import zlib
from urllib.parse import quote

import stack_pilot as pilot
from stack_devices import device_wheels


def frames(record):
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > 256 * 1024:
        raise ValueError("Oversize pilot record")
    body = base64.b64encode(zlib.compress(raw)).decode()
    sha = hashlib.sha256(raw).hexdigest()
    parts = [body[i : i + 1024] for i in range(0, len(body), 1024)]
    return [f"PBSTACK1 {sha} {i}/{len(parts)} {s}" for i, s in enumerate(parts)]


def decode(log):
    lines = re.findall(r"PBSTACK1 ([a-f0-9]{64}) (\d+)/(\d+) ([A-Za-z0-9+/=]+)", log)
    if not lines or len(lines) > 350:
        raise ValueError("Missing or excessive evidence")
    sha = lines[0][0]
    if any(
        (s, i, n) != (sha, str(pos), str(len(lines))) or len(part) > 1024
        for pos, (s, i, n, part) in enumerate(lines)
    ):
        raise ValueError("Duplicate, truncated or reordered evidence")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(base64.b64decode("".join(t[3] for t in lines), validate=True), 256 * 1024 + 1)
    if (
        not decoder.eof
        or decoder.unused_data
        or len(raw) > 256 * 1024
        or hashlib.sha256(raw).hexdigest() != sha
    ):
        raise ValueError("Corrupt evidence")
    return json.loads(raw)


def clean_map(values, pattern):
    if not isinstance(values, dict) or not all(
        re.fullmatch("[a-z0-9][a-z0-9-]{0,149}", k) and isinstance(v, str) and re.fullmatch(pattern, v)
        for k, v in values.items()
    ):
        raise ValueError("Invalid package metadata")
    return values


def project(probe):
    # Only schema fields are eligible to leave the machine. Apply again at the controller.
    result = {}
    for key in ("abi", "python", "os", "kernel", "driver", "hip", "gfx"):
        value = probe[key]
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.+\-]{0,128}", value):
            raise ValueError("Unexpected runtime value")
        result[key] = value
    for key in ("consistent", "gpu_ok", "venv"):
        if type(probe[key]) is not bool:
            raise ValueError("Invalid runtime flag")
        result[key] = probe[key]
    result["packages"] = clean_map(probe["packages"], r"[a-zA-Z0-9_.+!\-]{1,120}")
    result["git"] = clean_map(probe["git"], "[0-9a-f]{40}")
    result["duplicates"] = sorted(clean_map({k: "x" for k in probe["duplicates"]}, "x"))
    return result


def validate(record, plan, target, dispatch):
    expected = {
        "schema": 1,
        "commit": plan["commit"],
        "intent": plan["intent"],
        "inputs": target["inputs"],
        "book": target["book"],
        "os": target["os"],
        "device": target["device"],
        "locale": target["locale"],
        "dispatch": dispatch,
    }
    lock = None
    if "lane" in plan:
        import stack_frozen

        if not dispatch.endswith("/" + plan["lane"]):
            raise ValueError("Mismatched lock selection")
        data, lock = stack_frozen.select(target["book"], target["os"], plan["lane"], device=target["device"])
        expected["lock"] = lock["digest"]
        if target["lock"] != lock["digest"]:
            raise ValueError("Wrong package lock")
    else:
        data = pilot.intent()
    if any(record.get(key) != value for key, value in expected.items()):
        raise ValueError("Evidence is for another target, source, attempt or stack")
    shared = plan.get("layout") == "shared"
    if shared != ("/shared/" in dispatch) or (not shared and "shared" in record):
        raise ValueError("Mismatched installation layout")
    if shared and "shared" in record:
        import stack_shared

        expected["shared"] = stack_shared.verify_proof(record["shared"], lock)
    statuses = record["steps"]
    if (
        [s[0] for s in statuses] != target["steps"]
        or not statuses
        or any(len(s) != 2 or s[1] not in ("pass", "fail", "skip") for s in statuses)
    ):
        raise ValueError("Missing or unexpected README steps")
    runtime = project(record["runtime"]) if record["runtime"] else {}
    wheels = clean_map(record["wheels"], "[0-9a-f]{64}")
    if pilot.digest(data) != plan["intent"]:
        raise ValueError("Plan does not match the checked-out manifest")
    profile = data["profiles"][target["profile"]]
    pkgs = runtime.get("packages", {})
    complete = (
        (not shared or "shared" in expected)
        and all(s[1] == "pass" for s in statuses)
        and bool(runtime)
        and runtime["os"] == target["os"]
        and runtime["venv"]
        and runtime["abi"]
        and runtime["python"]
        and runtime["driver"]
        and runtime["hip"]
        and runtime["gpu_ok"]
        and runtime["gfx"] == data["gfx"]
        and runtime["consistent"]
        and not runtime["duplicates"]
        and not any(n.startswith("nvidia-") for n in pkgs)
        and all(pkgs.get(k) == profile[k] for k in pilot.AMD)
        and "transformers" in pkgs
        and (
            target["profile"] != "shared"
            or (
                all(
                    pkgs.get(k) == pilot.stack_build.VERSION and k in wheels
                    for k in ("rocm", "rocm-sdk-core", "rocm-sdk-libraries")
                )
                and all(
                    pkgs.get(k) == (pilot.stack_build.VERSION if name == "rocm" else profile[name]) and k in wheels
                    for k, name in device_wheels(data["gfx"]).items()
                )
                and all(k in wheels for k in pkgs if k in pilot.AMD_WHEELS)
            )
        )
        and all(k in wheels for k in pilot.AMD)
        and (
            target["profile"] != "unsloth"
            or lock is not None
            or runtime["git"].get("unsloth")
            == data["playbooks"][target["book"]]["packages"][0].split("@")[-1]
        )
    )
    if lock is not None:
        complete = complete and stack_frozen.matches(lock, runtime, wheels)
    item = data["playbooks"][target["book"]]
    for spec in item["packages"] + item.get(target["os"], []) + profile["bootstrap"]:
        name = re.split(r"[\[ <>=!]", spec, maxsplit=1)[0].replace("_", "-").lower()
        complete = complete and name in pkgs
        if "==" in spec:
            complete = complete and pkgs.get(name) == spec.split("==")[1]
    return {**expected, "steps": statuses, "runtime": runtime, "wheels": wheels, "verified": bool(complete)}


def collect(run, test, plan, target, dispatch):
    """Join a bounded, allowlisted record to the native attempt that actually counted."""
    import orchestrai_trigger as trigger

    job, execution = test["job_id"], test["execution_id"]
    if not all(
        re.fullmatch(r"[a-zA-Z0-9_.~-]{1,150}", i) and i not in (".", "..") for i in (run, job, execution)
    ):
        raise ValueError("Invalid result identity")
    path = f"/runs/{quote(run, safe='')}/jobs/{quote(job, safe='')}/log?stream=stdout"
    log = trigger.api(trigger.control_plane(), "GET", path, retry_seconds=45)
    if log.get("run_id") != run or log.get("job_id") != job or log.get("stream") != "stdout":
        raise ValueError("Incorrect result binding")
    row = validate(decode(log["log"]), plan, target, dispatch)
    attempt = test.get("attempt")
    if type(attempt) is not int or attempt < 1:
        raise ValueError("Missing attempt")
    row.update(
        run_id=run,
        execution_id=execution,
        attempt=attempt,
        native_pass=test.get("outcome") == "passed",
        flaky=test.get("flaky") is not False,
    )
    row["verified"] = row["verified"] and row["native_pass"] and not row["flaky"]
    return row


def save(directory, key, batch, verdict):
    import stack_frozen

    plan = stack_frozen.plan(os.environ["STACK_SET"], os.environ.get("STACK_LAYOUT", "clean"), batch["arch"])
    if len(verdict.tests) != 1 or plan["commit"] != os.environ["GITHUB_SHA"]:
        raise ValueError("Missing or ambiguous execution")
    (target,) = [t for t in plan["targets"] if t["book"] == key and t["os"] == batch["platform"]]
    row = collect(os.environ["RUN_ID"], verdict.tests[0], plan, target, pilot.dispatch_id())
    (directory / "bom.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
    return row["verified"]
