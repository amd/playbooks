# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Use real isolated interpreters and tiny local test wheels. No network or real GPU packages."""

import hashlib
import json
import platform
import stat
import subprocess
import sys
import tempfile
import unittest
import venv
import zipfile
from pathlib import Path

import stack_replay as replay


def wheel(root, name, version, requires=""):
    stem = name.replace("-", "_")
    dist = f"{stem}-{version}.dist-info"
    path = root / f"{stem}-{version}-py3-none-any.whl"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    if requires:
        metadata += f"Requires-Dist: {requires}\n"
    files = {
        f"{stem}/__init__.py": f"__version__ = '{version}'\n",
        f"{dist}/METADATA": metadata,
        f"{dist}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    files[f"{dist}/RECORD"] = "".join(f"{k},,\n" for k in [*files, f"{dist}/RECORD"])
    with zipfile.ZipFile(path, "w") as archive:
        for key, value in files.items():
            archive.writestr(key, value)
    return [version, hashlib.sha256(path.read_bytes()).hexdigest()]


def sites(folder):
    return Path(
        replay.run(folder, "-c", "import sysconfig;print(sysconfig.get_path('purelib'))").decode().strip()
    )


class Replay(unittest.TestCase):
    def test_hashes_and_independent_consumers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheelhouse = root / "wheels"
            wheelhouse.mkdir()
            wheels = {
                "pilot-base": wheel(wheelhouse, "pilot-base", "2.14"),
                "pilot-extra": wheel(wheelhouse, "pilot-extra", "1", "pilot-base==2.14"),
            }
            # Use this interpreter's actual ensurepip seed, including setuptools on older Python.
            base = root / "base"
            venv.create(base, with_pip=True)
            seed = json.loads(replay.run(base, str(replay.PROBE)).splitlines()[-1])["packages"]
            lock = {
                "os": platform.system().lower(),
                "python": platform.python_version(),
                "abi": sys.implementation.cache_tag,
                "seed": seed,
                "wheels": wheels,
            }
            clean = root / "clean"
            installed = replay.replay(lock, clean, wheelhouse)
            self.assertEqual(installed["packages"]["pilot-extra"], "1")
            self.assertFalse(installed["gpu_ok"])
            with self.assertRaises(FileExistsError):
                replay.replay(lock, clean, wheelhouse)
            with self.assertRaises(ValueError):
                replay.replay({**lock, "abi": "wrong"}, root / "wrong", wheelhouse)
            with self.assertRaises(subprocess.CalledProcessError):
                replay.install(base, {"pilot-base": ["2.14", "0" * 64]}, wheelhouse)
            replay.install(base, {"pilot-base": wheels["pilot-base"]}, wheelhouse)
            lib = sites(base)
            module = lib / "pilot_base" / "__init__.py"
            digest = hashlib.sha256(module.read_bytes()).hexdigest()
            # Probe .pth visibility only with disposable fixtures. Keep this mode out of live jobs.
            consumer = root / "consumer"
            venv.create(consumer, with_pip=True)
            local = sites(consumer)
            (local / "pilot.pth").write_text(str(lib) + "\n")
            constraint = root / "base.txt"
            constraint.write_text("pilot-base==2.14\n")
            module.chmod(stat.S_IREAD)
            try:
                replay.run(
                    consumer,
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--find-links",
                    str(wheelhouse),
                    "-c",
                    str(constraint),
                    "pilot-extra==1",
                )
                replay.run(consumer, "-m", "pip", "check")
                location = (
                    replay.run(consumer, "-c", "import pilot_base;print(pilot_base.__file__)")
                    .decode()
                    .strip()
                )
                self.assertEqual(Path(location).resolve(), module.resolve())
                self.assertTrue((local / "pilot_extra").is_dir())
                self.assertFalse((lib / "pilot_extra").exists())
                self.assertFalse((local / "pilot_base").exists())
                wheel(wheelhouse, "pilot-base", "2.11")
                with self.assertRaises(subprocess.CalledProcessError) as err:
                    replay.run(
                        consumer,
                        "-m",
                        "pip",
                        "install",
                        "--no-index",
                        "--find-links",
                        str(wheelhouse),
                        "-c",
                        str(constraint),
                        "pilot-base<2.12",
                    )
                self.assertIn(b"ResolutionImpossible", err.exception.stderr)
                self.assertEqual(hashlib.sha256(module.read_bytes()).hexdigest(), digest)
                self.assertFalse((local / "pilot_base").exists())
            finally:
                module.chmod(stat.S_IREAD | stat.S_IWRITE)
