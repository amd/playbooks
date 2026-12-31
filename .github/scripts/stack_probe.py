# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Invoked under the selected playbook interpreter with -I, never the controller."""

import importlib.metadata
import json
import platform
import re
import subprocess
import sys
from pathlib import Path


def inspect(base=None):
    packages = {}
    git = {}
    duplicates = set()
    for dist in importlib.metadata.distributions():
        name = re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,149}", name):
            raise ValueError("Invalid package identifier")
        if name in packages:
            duplicates.add(name)
        packages[name] = dist.version
        direct = dist.read_text("direct_url.json")
        if direct:
            vcs = json.loads(direct).get("vcs_info", {})
            if vcs.get("vcs") == "git" and re.fullmatch("[0-9a-f]{40}", vcs.get("commit_id", "")):
                git[name] = vcs["commit_id"]
    cfg = Path(sys.prefix) / "pyvenv.cfg"
    isolated = cfg.is_file() and re.search(
        r"(?im)^include-system-site-packages\s*=\s*false\s*$", cfg.read_text(encoding="utf-8")
    )
    result = {
        "python": platform.python_version(),
        "abi": sys.implementation.cache_tag,
        "os": "windows" if sys.platform == "win32" else "linux",
        "kernel": platform.release(),
        "packages": packages,
        "git": git,
        "duplicates": sorted(duplicates),
        "hip": "",
        "gfx": "",
        "gpu_ok": False,
        "driver": "",
        "venv": sys.prefix != sys.base_prefix and bool(isolated),
        "consistent": subprocess.run(
            [sys.executable, "-I", "-m", "pip", "check"], capture_output=True, timeout=60, check=False
        ).returncode
        == 0,
    }
    if sys.platform == "win32":
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_VideoController | Where-Object AdapterCompatibility -match 'AMD|Advanced Micro' | Select-Object -First 1 -ExpandProperty DriverVersion",
        ]
        try:
            result["driver"] = subprocess.check_output(cmd, text=True, timeout=15).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    elif Path("/sys/module/amdgpu").is_dir():
        version = Path("/sys/module/amdgpu/version")
        result["driver"] = (
            version.read_text().strip() if version.is_file() else "amdgpu-" + platform.release()
        )
    try:
        import torch

        origin = base or Path(sys.prefix)
        if not Path(torch.__file__).resolve().is_relative_to(origin.resolve()):
            raise ValueError("torch imported from outside the selected installation")
        result["hip"] = torch.version.hip or ""
        if result["hip"] and torch.cuda.is_available():
            result["gfx"] = torch.cuda.get_device_properties(0).gcnArchName.split(":")[0]
            result["gpu_ok"] = (torch.ones(2, device="cuda") + 1).sum().item() == 4
    except (ImportError, OSError, RuntimeError, AttributeError, AssertionError, ValueError):
        # Keep a broken extension's raw exception and local paths off the controller.
        result["gpu_ok"] = False
    return result


if __name__ == "__main__":
    base = Path(sys.argv[1]) if len(sys.argv) == 2 else None
    print(json.dumps(inspect(base), separators=(",", ":")))
