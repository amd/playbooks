# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

import unittest
from unittest.mock import patch

import stack_candidate as candidate
import stack_pilot as pilot
import stack_policy as policy


class Policy(unittest.TestCase):
    def test_index_rejects_one_os_yanked_mismatched_abi_and_prereleases(self):
        def listing(url):
            name = url.split("/")[-2]
            current = pilot.intent()["profiles"]["shared"][name].split("+")[0]
            return "\n".join(
                f'<a {flags} href="{name}-{v}%2Brocm10.2.0-{tags}-{os}.whl"></a>'
                for os in ("win_amd64", "linux_x86_64")
                for v, tags, flags in (
                    (current, "cp312-cp312", ""),
                    ("9.0", "py3-none", ""),
                    ("10.0", "cp313-cp313", ""),
                    ("11.0a0", "py3-none", ""),
                    ("12.0", "py3-none", "data-yanked"),
                    ("13.0" if os == "win_amd64" else "14.0", "py3-none", ""),
                )
            )

        with patch.object(candidate, "fetch", side_effect=listing):
            result = candidate.preview("cp312")
        self.assertEqual({result["shared"][name] for name in pilot.AMD}, {"9.0+rocm10.2.0"})
        self.assertEqual(
            {(x["book"], x["os"]) for x in result["affected"]},
            {(b, s) for b in pilot.BOOKS[:2] for s in pilot.PLATFORMS},
        )
        self.assertFalse(result["resolved"])
        with self.assertRaises(ValueError):
            candidate.candidate("cp312", lambda url: "")

    def test_lane_requires_real_baseline_and_exact_changed_inputs(self):
        row = pilot.plan()["targets"][0]
        lock = {**row, "wheels": {"torch": ["2.14", "a" * 64]}}
        self.assertEqual(policy.decide("pr", row, None), "needs_baseline")
        self.assertEqual(policy.decide("pr", row, lock), "replay")
        self.assertEqual(policy.decide("pr", {**row, "inputs": "new"}, lock), "check_proposed_lock")
        self.assertEqual(policy.decide("weekly", row, lock), "replay")
        self.assertEqual(policy.decide("nightly", row, lock), "needs_resolution")
        previous = {"status": "passed", "fingerprint": policy.identity(lock, "v1")}

        def select(resolved, provision="v1", recheck=False):
            return policy.decide(
                "nightly", row, lock, resolved, previous, provision=provision, recheck=recheck
            )

        self.assertEqual(select(lock), "skip")
        self.assertEqual(select({**lock, "source": "unrelated"}), "skip")
        self.assertEqual(select(lock, "v2"), "candidate")
        self.assertEqual(select({**lock, "wheels": {"torch": ["2.15", "b" * 64]}}), "candidate")
        previous["status"] = "blocked"
        self.assertEqual(select(lock), "hold")
        self.assertEqual(select(lock, recheck=True), "candidate")
        previous["status"] = "inconclusive"
        self.assertEqual(select(lock), "candidate")

    def test_matched_controls(self):
        a = {
            "target": "halo/linux/book",
            "host": "pool-1",
            "image": "ubuntu",
            "driver": "a",
            "python": "3.12",
            "workload": "same",
            "run": "1",
            "workspace": "1",
            "lock": "proposed",
            "clean": True,
            "flaky": False,
            "complete": True,
            "status": "failed",
        }
        b = dict(a, run="2", workspace="2", lock="prior", status="passed")

        def check(**changes):
            return policy.diagnose(a, {**b, **changes}, "proposed", "prior")

        self.assertEqual(check(), "candidate_suspect")
        self.assertEqual(check(status="failed"), "baseline_failed")
        for changes in (
            {"run": "1"},
            {"workspace": "1"},
            {"flaky": True},
            {"image": "other"},
            {"clean": False},
            {"lock": "unknown"},
            {"driver": "b"},
            {"complete": False},
            {"status": "timeout"},
        ):
            self.assertEqual(check(**changes), "inconclusive")
