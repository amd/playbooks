# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Preview a common stable AMD update without changing the install manifest."""

import argparse
import json
import re
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import stack_build
import stack_pilot as pilot


class Listing(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "a" and attrs.get("href") and "data-yanked" not in attrs:
            self.names.append(unquote(urlsplit(attrs["href"]).path.split("/")[-1]))


def available(name, html, abi):
    listing = Listing()
    listing.feed(html)
    platforms = {"linux_x86_64": set(), "win_amd64": set()}
    if not re.fullmatch("cp3[0-9]{2}", abi):
        raise ValueError("Expected a CPython ABI such as cp312")
    for filename in listing.names:
        match = re.fullmatch(
            re.escape(name)
            + r"-(\d+(?:\.\d+)+)\+rocm"
            + re.escape(stack_build.VERSION)
            + rf"-(?:{abi}-{abi}|py3-none)-(linux_x86_64|win_amd64)\.whl",
            filename,
        )
        if match:
            platforms[match[2]].add(tuple(map(int, match[1].split("."))))
    return set.intersection(*platforms.values())


def candidate(abi, fetch):
    data = pilot.intent()
    profile = data["profiles"]["shared"]
    if profile["index"] != "https://stable.repo.amd.com/rocm/whl-next/":
        raise ValueError("Expected the stable wheel source")
    for name in pilot.AMD:
        versions = available(name, fetch(profile["index"] + name + "/"), abi)
        current = tuple(map(int, profile[name].split("+")[0].split(".")))
        if current not in versions:
            raise ValueError(f"Current {name} missing from the common stable wheel set")
        profile[name] = ".".join(map(str, max(versions))) + "+rocm" + stack_build.VERSION
    return data


def fetch(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        page = response.read(2**21)
    if len(page) == 2**21:
        raise ValueError("Oversized listing")
    return page.decode("utf-8")


def preview(abi):
    baseline = pilot.plan()
    data = candidate(abi, fetch)
    proposed = pilot.plan(data)
    changed = [
        {"book": row["book"], "os": row["os"], "from": prior["inputs"], "to": row["inputs"]}
        for prior, row in zip(baseline["targets"], proposed["targets"], strict=True)
        if row["inputs"] != prior["inputs"]
    ]
    return {
        "schema": 1,
        "abi": abi,
        "source": baseline["commit"],
        "current": baseline["intent"],
        "proposed": proposed["intent"],
        "shared": data["profiles"]["shared"],
        "affected": changed,
        "resolved": False,
        "promoted": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--abi", default="cp312")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = preview(args.abi)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Stable versions available on both systems:", *(report["shared"][k] for k in pilot.AMD))
    print(len(report["affected"]), "changed targets. Resolution and hardware evidence still required.")
