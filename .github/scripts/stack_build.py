# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""Build the pinned, target-dependent ROCm metapackage outside the workload venv."""

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path

VERSION = "10.2.0"
WHEEL = f"rocm-{VERSION}-py3-none-any.whl"
ARCHIVE = f"rocm-{VERSION}.tar.gz"
SOURCE = "https://stable.repo.amd.com/rocm/whl-next/rocm/" + ARCHIVE
SHA256 = "1ed367cf6fcaeb183ac2cb930605320c6486888881b7d523c998f521f328f027"
TOOLS = (
    "setuptools==80.9.0 --hash=sha256:062d34222ad13e0cc312a4c02d73f059e86a4acbfbdea8f8f76b28c99f306922\n"
    "wheel==0.45.1 --hash=sha256:708e7481cc80179af0e556bbf0cc00b8444c7321e2700b8d8580231d13017248\n"
)


def check_wheel(path, version=VERSION, *, gfx="gfx1151"):
    with zipfile.ZipFile(path) as archive:
        raw = archive.read(f"rocm-{version}.dist-info/METADATA")
    meta = BytesParser().parsebytes(raw)
    dependencies = meta.get_all("Requires-Dist", [])
    if (
        meta.get("Name") != "rocm"
        or meta.get("Version") != version
        or not any(
            dep.startswith(f"rocm-sdk-device-{gfx}=={version}") and 'extra == "device"' in dep
            for dep in dependencies
        )
    ):
        raise ValueError("Unexpected ROCm metapackage or device family")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download_verified(url, destination, digest, limit):
    sha = hashlib.sha256()
    options = {}
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        # Match pip's trust sources on fresh lab images. Keep certificate
        # chain, hostname and the independent source digest checks enabled.
        import ssl
        from pip._vendor import certifi

        context = ssl.create_default_context()
        context.load_verify_locations(cafile=certifi.where())
        options["context"] = context
    with urllib.request.urlopen(url, timeout=90, **options) as response, destination.open("xb") as output:
        while part := response.read(1024 * 1024):
            if output.tell() + len(part) > limit:
                raise ValueError("Oversize source archive")
            output.write(part)
            sha.update(part)
    if sha.hexdigest() != digest:
        raise ValueError("Package source changed")


def build_sdist(destination, url, digest, archive, tools, limit=1024 * 1024, *, gfx="gfx1151"):
    """Check the complete archive before invoking its build backend."""
    destination = destination.resolve()
    with tempfile.TemporaryDirectory(prefix="pb-") as temp:
        root = Path(temp)
        if Path(archive).name != archive or not archive.endswith(".tar.gz"):
            raise ValueError("Unexpected archive filename")
        download_verified(url, root / archive, digest, limit)
        (root / "build.txt").write_text(tools, encoding="utf-8")
        venv.create(root / "builder", with_pip=True)
        python = root / "builder" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("PIP_", "PYTHON", "UV_", "ROCM_", "SETUPTOOLS_"))
        }
        env.update(
            PIP_CONFIG_FILE=os.devnull,
            ROCM_SDK_TARGET_FAMILY=gfx,
            SOURCE_DATE_EPOCH="1704067200",
            PYTHONHASHSEED="0",
            PYTHONNOUSERSITE="1",
            VIRTUAL_ENV=str(root / "builder"),
        )

        def pip(*args):
            subprocess.run(
                [str(python), "-I", "-m", "pip", "--disable-pip-version-check", "--no-cache-dir", *args],
                cwd=root,
                env=env,
                check=True,
                timeout=300,
                stdout=subprocess.DEVNULL,
            )

        pip(
            "install",
            "--index-url",
            "https://pypi.org/simple",
            "--no-deps",
            "--require-hashes",
            "--only-binary=:all:",
            "--force-reinstall",
            "-r",
            "build.txt",
        )
        pip(
            "wheel",
            "--no-build-isolation",
            "--no-index",
            "--no-deps",
            "--wheel-dir",
            str(destination),
            archive,
        )


def build(destination, gfx="gfx1151"):
    destination.mkdir()
    build_sdist(destination, SOURCE, SHA256, ARCHIVE, TOOLS, gfx=gfx)
    return check_wheel(destination / WHEEL, gfx=gfx)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify-repeat", action="store_true")
    opts = parser.parse_args()
    digest = build(opts.out)
    print(WHEEL, "gfx1151", digest)
    if opts.verify_repeat:
        with tempfile.TemporaryDirectory() as tmp:
            if build(Path(tmp) / "second") != digest:
                sys.exit("Clean builds of ROCm differ")
        print("Repeated build matched")
