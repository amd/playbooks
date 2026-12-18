#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""
Regression tests for run_playbook_tests.py setup resolution.

Guards issue #677: a @setup defined only under one @os block must not emit
"Setup '...' has no command for platform '...'" warnings when building the
other platform's view. setup= is resolved only for tests that survive
platform/device filtering, so a filtered-out test never triggers the warning.
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "run_playbook_tests", Path(__file__).with_name("run_playbook_tests.py")
)
rpt = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rpt)

# activate-venv is defined only inside @os:linux and referenced only by the
# Linux test; the Windows test uses no setup. This mirrors comfyui-image-gen.
FIXTURE = """\
<!-- @os:linux -->
<!-- @setup:id=activate-venv command="source venv/bin/activate" -->
<!-- @test:id=deps-linux timeout=60 setup=activate-venv -->
```bash
echo linux
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=deps-windows timeout=60 -->
```powershell
echo windows
```
<!-- @test:end -->
<!-- @os:end -->
"""

WARNING_SUBSTR = "has no command for platform"


def _extract(view):
    """Return (test_list, stdout) for extracting the fixture for `view`."""
    with tempfile.TemporaryDirectory() as d:
        readme = Path(d) / "README.md"
        readme.write_text(FIXTURE, encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            tests = rpt.extract_tests(readme, view)
    return tests, buf.getvalue()


class SetupResolutionTest(unittest.TestCase):
    def test_windows_view_has_no_setup_warning_for_linux_only_setup(self):
        tests, out = _extract("windows")
        self.assertNotIn(WARNING_SUBSTR, out, "spurious setup warning on Windows view (#677)")
        self.assertEqual([t.id for t in tests], ["deps-windows"])
        self.assertIsNone(tests[0].setup)

    def test_linux_view_still_resolves_setup(self):
        tests, out = _extract("linux")
        self.assertNotIn(WARNING_SUBSTR, out)
        self.assertEqual([t.id for t in tests], ["deps-linux"])
        self.assertEqual(tests[0].setup, "source venv/bin/activate")

    def test_a_multi_line_setup_is_refused(self):
        """The bash wrapper checks only a setup's final status, so a setup is one line."""
        fixture = FIXTURE.replace('command="source venv/bin/activate"',
                                  'command="[ -d venv ] && source venv/bin/activate\nexport X=1"')
        with tempfile.TemporaryDirectory() as d:
            readme = Path(d) / "README.md"
            readme.write_text(fixture, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaisesRegex(ValueError, "deps-linux.*one line"):
                rpt.extract_tests(readme, "linux")


# activate-venv exists only where create-venv ran, so a device outside that
# @device: block must not resolve it (zh-CN llama-factory on grgh).
DEVICE_FIXTURE = """\
<!-- @device:halo -->
<!-- @test:id=create-venv timeout=60 -->
```bash
python3 -m venv env
```
<!-- @test:end -->
<!-- @setup:id=activate-venv command="source env/bin/activate" -->
<!-- @device:end -->
<!-- @test:id=verify-env timeout=60 setup=activate-venv -->
```bash
python -c "import torch"
```
<!-- @test:end -->
"""


class SetupDeviceScopeTest(unittest.TestCase):
    def _extract(self, device):
        with tempfile.TemporaryDirectory() as d:
            readme = Path(d) / "README.md"
            readme.write_text(DEVICE_FIXTURE, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                return rpt.extract_tests(readme, "linux", device)

    def test_device_with_the_setup_resolves_it(self):
        tests = self._extract("halo")
        self.assertEqual([t.id for t in tests], ["create-venv", "verify-env"])
        self.assertEqual(tests[1].setup, "source env/bin/activate")

    def test_device_without_the_setup_is_refused(self):
        with self.assertRaisesRegex(ValueError, "verify-env.*activate-venv.*'grgh'"):
            self._extract("grgh")


REPO = Path(__file__).resolve().parents[2]


def _cases():
    """Yield (label, readme, metadata, locale, localized_only, english_readme)."""
    for category in ("core", "supplemental"):
        for pb in sorted((REPO / "playbooks" / category).iterdir()):
            meta_file = pb / "playbook.json"
            if (pb / "README.md").is_file() and meta_file.is_file():
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                yield f"{category}/{pb.name}", pb / "README.md", meta, "", True, None
    for locale_dir in sorted((REPO / "localized-playbooks").iterdir()):
        for category in ("core", "supplemental"):
            base = locale_dir / category
            for pb in sorted(base.iterdir()) if base.is_dir() else []:
                if not (pb / "README.md").is_file():
                    continue
                meta = rpt.load_merged_metadata(locale_dir.name, category, pb.name, REPO)
                english = REPO / "playbooks" / category / pb.name / "README.md"
                yield (f"{locale_dir.name}/{category}/{pb.name}", pb / "README.md", meta,
                       locale_dir.name, meta["localized_only"],
                       None if meta["localized_only"] or not english.is_file() else english)


def _select(readme, platform, device, locale="", localized_only=True):
    with contextlib.redirect_stdout(io.StringIO()):
        return rpt.extract_tests(readme, platform, device, repo_root=REPO,
                                 locale=locale, localized_only=localized_only)


class RepoPlaybookSelectionTest(unittest.TestCase):
    """Every playbook as CI selects it, for each tested device and platform."""

    def test_every_selected_test_has_its_setup(self):
        problems = []
        for label, readme, meta, locale, localized_only, _ in _cases():
            for device, platforms in meta.get("tested_platforms", {}).items():
                for platform in platforms:
                    try:
                        _select(readme, platform, device, locale, localized_only)
                    except ValueError as exc:
                        problems.append(f"{label} {device}/{platform}: {exc}")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_localized_overlay_selects_every_english_test(self):
        # continue_on_error checks cannot fail a run, so a localized dependency
        # that lags behind on one is not a selection defect.
        problems = []
        for label, readme, meta, locale, localized_only, english in _cases():
            if english is None:
                continue
            for device, platforms in meta.get("tested_platforms", {}).items():
                for platform in platforms:
                    try:
                        want = [t.id for t in _select(english, platform, device)
                                if not t.continue_on_error]
                        got = {t.id for t in _select(readme, platform, device,
                                                     locale, localized_only)}
                    except ValueError as exc:
                        problems.append(f"{label} {device}/{platform}: {exc}")
                        continue
                    missing = [t for t in want if t not in got]
                    if missing:
                        problems.append(f"{label} {device}/{platform}: missing {missing}")
        self.assertEqual(problems, [], "\n".join(problems))


class TimeoutOutputTest(unittest.TestCase):
    def test_a_timed_out_test_keeps_what_it_printed(self):
        test = rpt.TestBlock(id="hangs", timeout=1, code="echo waiting for the lock\nsleep 5")
        with tempfile.TemporaryDirectory() as d:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                result = rpt.run_test(test, Path(d), Path(d))
            saved = (Path(d) / "hangs_stdout.txt").read_text(encoding="utf-8")
        self.assertEqual((result.success, result.error_message), (False, "Test timed out after 1 seconds"))
        self.assertIn("waiting for the lock", result.stdout)
        self.assertIn("waiting for the lock", saved)
        self.assertIn("waiting for the lock", buf.getvalue())

    @unittest.skipIf(os.name == "nt", "bash step")
    def test_a_timeout_kills_the_child_holding_the_output(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "pid"
            script = f"sleep 60 & echo $! > {pidfile}; wait"
            start = time.monotonic()
            with mock.patch.object(rpt.os, "isatty", return_value=False):  # as in CI
                _, timed_out, _, _ = rpt.run_step_command(["bash", "-c", script], d, 1, dict(os.environ))
            self.assertLess(time.monotonic() - start, 10)
            self.assertTrue(timed_out)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pidfile.read_text()), 0)


@unittest.skipIf(sys.platform == "win32", "bash test")
class SetupFailureTest(unittest.TestCase):
    def run_block(self, setup, language="bash", code="echo test body ran"):
        test = rpt.TestBlock(id="uses-venv", timeout=30, setup=setup, language=language, code=code)
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            return rpt.run_test(test, Path(d), Path(d))

    def test_a_failed_setup_stops_the_test(self):
        """A venv that a skipped step never created must not fall back to system Python."""
        result = self.run_block("source missing-env/bin/activate")
        self.assertFalse(result.success)
        self.assertNotIn("test body ran", result.stdout)
        self.assertIn("setup failed", result.stderr)

    def test_an_early_failure_in_a_multi_command_setup_stops_the_test(self):
        result = self.run_block("false; export SETUP_OK=1")
        self.assertFalse(result.success)
        self.assertNotIn("test body ran", result.stdout)

    def test_a_failed_guard_in_a_setup_stops_the_test(self):
        """set -e ignores a failure before the last command of an && list."""
        result = self.run_block("[ -d missing-env ] && source missing-env/bin/activate")
        self.assertFalse(result.success)
        self.assertNotIn("test body ran", result.stdout)
        self.assertIn("setup failed", result.stderr)

    def test_a_failing_command_in_a_setup_pipeline_stops_the_test(self):
        result = self.run_block("false | cat")
        self.assertFalse(result.success)
        self.assertNotIn("test body ran", result.stdout)

    def test_a_failed_setup_stops_python_and_unknown_language_tests(self):
        for language, code in (("python", "print('test body ran')"), ("console", "echo test body ran")):
            with self.subTest(language=language):
                result = self.run_block("false; true", language, code)
                self.assertFalse(result.success)
                self.assertNotIn("test body ran", result.stdout)
                self.assertIn("setup failed", result.stderr)

    def test_a_real_venv_activation_passes_under_set_e(self):
        """Every bash setup in the playbooks is `source <venv>/bin/activate`."""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "assets").mkdir()  # tests run in the playbook's assets folder
            subprocess.run([sys.executable, "-m", "venv", "env"], cwd=Path(d) / "assets", check=True)
            test = rpt.TestBlock(id="uses-venv", timeout=30, setup="source env/bin/activate",
                                 code='echo "test body ran in $VIRTUAL_ENV"')
            with contextlib.redirect_stdout(io.StringIO()):
                result = rpt.run_test(test, Path(d), Path(d))
        self.assertTrue(result.success, result.stderr)
        self.assertIn("test body ran in ", result.stdout)
        self.assertIn("env", result.stdout.split("test body ran in ", 1)[1])

    def test_a_working_setup_still_runs_the_test(self):
        result = self.run_block("export SETUP_OK=1", code='false; echo "test body ran $SETUP_OK"')
        self.assertTrue(result.success, result.stderr)  # set -e does not leak into the body
        self.assertIn("test body ran 1", result.stdout)


POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


@unittest.skipUnless(POWERSHELL, "needs powershell or pwsh")
class PowerShellSetupFailureTest(unittest.TestCase):
    BODY = "Get-Item missing-file 2>$null; Write-Output \"test body ran $env:VIRTUAL_ENV\""
    NATIVE_FAIL = "cmd /c exit 3" if sys.platform == "win32" else "sh -c 'exit 3'"
    NATIVE_STDERR_OK = 'cmd /c "echo harmless 1>&2"' if sys.platform == "win32" else "sh -c 'echo harmless >&2'"

    def run_setup(self, setup, cwd, *flags, before=""):
        script = before + rpt.powershell_with_setup(setup, self.BODY)
        return subprocess.run([POWERSHELL, "-NoProfile", *flags, "-Command", script],
                              cwd=cwd, capture_output=True, text=True, timeout=60)

    def make_venv(self, d):
        subprocess.run([sys.executable, "-m", "venv", "env"], cwd=d, check=True)
        return str(Path("env", "Scripts" if sys.platform == "win32" else "bin", "Activate.ps1"))

    def test_a_working_activation_runs_the_body_in_the_venv(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_setup(self.make_venv(d), d)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("test body ran", proc.stdout)  # the body's own errors do not stop it
        self.assertIn("env", proc.stdout.split("test body ran", 1)[1])

    def test_a_failed_setup_stops_the_test(self):
        for setup in ("missing-env\\Scripts\\activate", self.NATIVE_FAIL,
                      f"{self.NATIVE_FAIL}; $env:SETUP_OK = '1'",
                      "Get-Item missing-file; $env:SETUP_OK = '1'"):
            with self.subTest(setup=setup), tempfile.TemporaryDirectory() as d:
                proc = self.run_setup(setup, d)
                self.assertNotEqual(proc.returncode, 0)
                self.assertNotIn("test body ran", proc.stdout)
                self.assertIn("setup failed", proc.stderr)

    def test_the_setup_error_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_setup("Get-Item \"it's-missing\"", d)  # quotes must not break the script
        self.assertIn("setup failed: ", proc.stderr)
        self.assertIn("it's-missing", proc.stderr)

    def test_a_native_command_writing_to_stderr_but_succeeding_passes(self):
        """Windows PowerShell 5.1 may turn native stderr into an error record under Stop."""
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_setup(self.NATIVE_STDERR_OK, d)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("test body ran", proc.stdout)

    def test_an_earlier_native_exit_code_does_not_fail_the_setup(self):
        """A profile or earlier command can leave $LASTEXITCODE nonzero."""
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_setup("$env:SETUP_OK = '1'", d, before=f"{self.NATIVE_FAIL}\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("test body ran", proc.stdout)

    @unittest.skipUnless(sys.platform == "win32", "run_test uses powershell.exe on Windows only")
    def test_run_test_stops_a_powershell_test_whose_setup_fails(self):
        """The production invocation: powershell -Command, with the profile loaded."""
        for setup, ok in (("$env:SETUP_OK = '1'", True), ("missing-env\\Scripts\\activate", False)):
            with self.subTest(setup=setup), tempfile.TemporaryDirectory() as d, \
                    contextlib.redirect_stdout(io.StringIO()):
                test = rpt.TestBlock(id="ps-setup", timeout=60, setup=setup, language="powershell",
                                     code="Write-Output 'test body ran'")
                result = rpt.run_test(test, Path(d), Path(d))
            self.assertEqual(result.success, ok, result.stderr)
            self.assertEqual("test body ran" in result.stdout, ok)

    @unittest.skipUnless(sys.platform == "win32", "execution policy is enforced on Windows only")
    def test_an_activation_blocked_by_execution_policy_stops_the_test(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_setup(self.make_venv(d), d, "-ExecutionPolicy", "Restricted")
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("test body ran", proc.stdout)


class LocalizedMetadataTest(unittest.TestCase):
    def _repo(self, d, localized_json=None, english=True):
        root = Path(d)
        if english:
            en = root / "playbooks" / "supplemental" / "pb"
            en.mkdir(parents=True)
            (en / "playbook.json").write_text(
                '{"id": "pb", "title": "T", "description": "D", "supported_platforms": {}}'
            )
        loc = root / "localized-playbooks" / "zh-CN" / "supplemental" / "pb"
        loc.mkdir(parents=True)
        (loc / "README.md").write_text("x")
        if localized_json is not None:
            (loc / "playbook.json").write_text(localized_json)
        return root

    def test_readme_only_overlay_inherits_english(self):
        with tempfile.TemporaryDirectory() as d:
            meta = rpt.load_merged_metadata("zh-CN", "supplemental", "pb", self._repo(d))
        self.assertFalse(meta["localized_only"])
        self.assertEqual(meta["title"], "T")

    def test_title_only_overlay_inherits_english(self):
        with tempfile.TemporaryDirectory() as d:
            root = self._repo(d, '{"id": "pb", "title": "Z"}')
            meta = rpt.load_merged_metadata("zh-CN", "supplemental", "pb", root)
        self.assertFalse(meta["localized_only"])
        self.assertEqual(meta["title"], "Z")
        self.assertIn("supported_platforms", meta)

    def test_explicit_localized_only_stays_strict(self):
        with tempfile.TemporaryDirectory() as d:
            root = self._repo(d, '{"id": "pb", "localized_only": true}')
            with self.assertRaisesRegex(ValueError, "missing"):
                rpt.load_merged_metadata("zh-CN", "supplemental", "pb", root)

    def test_readme_only_overlay_is_listed(self):
        with tempfile.TemporaryDirectory() as d:
            ids = rpt.list_localized_playbook_ids(self._repo(d), "zh-CN")
        self.assertEqual(ids, ["pb"])

    def test_region_only_playbook_without_metadata_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = self._repo(d, english=False)
            with self.assertRaisesRegex(ValueError, "ID mismatch"):
                rpt.load_merged_metadata("zh-CN", "supplemental", "pb", root)


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class LocalizedOverlaySourcesTest(unittest.TestCase):
    """A localized run copies the English playbook, never what English runs left in it.

    English runs work in the playbook's own assets/ folder of the shared
    checkout, so after one the folder holds its venv and its LlamaFactory
    clone. The localized run on the same machine must start without them.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.english = self.root / "playbooks" / "supplemental" / "pb"
        (self.english / "assets").mkdir(parents=True)
        (self.english / "README.md").write_text("english", encoding="utf-8")
        (self.english / "playbook.json").write_text("{}", encoding="utf-8")
        (self.english / "assets" / "config.yaml").write_text("tracked", encoding="utf-8")
        loc = self.root / "localized-playbooks" / "zh-CN" / "supplemental" / "pb"
        loc.mkdir(parents=True)
        (loc / "README.md").write_text("localized", encoding="utf-8")
        self._git("init", "-q")
        self._git("add", "-A")
        self._git("-c", "user.name=t", "-c", "user.email=t@example.com",
                  "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify",
                  "-m", "init")

    def tearDown(self):
        self._tmp.cleanup()

    def _git(self, *args):
        env = {k: v for k, v in os.environ.items() if k not in rpt.GIT_LOCATION_ENV}
        return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                              capture_output=True, text=True, env=env).stdout

    def _english_run_leftovers(self):
        assets = self.english / "assets"
        (assets / "LlamaFactory" / "src").mkdir(parents=True)
        (assets / "LlamaFactory" / "src" / "train.py").write_text("x", encoding="utf-8")
        (assets / "llamafactory-env" / "Scripts").mkdir(parents=True)
        (assets / "llamafactory-env" / "pyvenv.cfg").write_text("home = x", encoding="utf-8")
        (assets / "saves").mkdir()
        (assets / "saves" / "adapter.bin").write_bytes(b"\0")

    def _materialize(self):
        dest = Path(tempfile.mkdtemp(dir=self._tmp.name, prefix="localized-playbook-"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            path = rpt.materialize_localized_playbook(
                "zh-CN", "pb", dest, localized_only=False, repo_root=self.root)
        return path, out.getvalue()

    def test_english_leftovers_are_not_copied(self):
        self._english_run_leftovers()
        path, out = self._materialize()
        self.assertFalse((path / "assets" / "LlamaFactory").exists())
        self.assertFalse((path / "assets" / "llamafactory-env").exists())
        self.assertFalse((path / "assets" / "saves").exists())
        self.assertEqual((path / "assets" / "config.yaml").read_text(encoding="utf-8"), "tracked")
        self.assertEqual((path / "playbook.json").read_text(encoding="utf-8"), "{}")
        self.assertEqual((path / "README.md").read_text(encoding="utf-8"), "localized")
        self.assertIn("LlamaFactory", out)

    def test_english_leftovers_stay_where_they_are(self):
        # Nothing of the English run is removed: it is the English checkout.
        self._english_run_leftovers()
        self._materialize()
        self.assertTrue((self.english / "assets" / "LlamaFactory" / "src" / "train.py").is_file())
        self.assertTrue((self.english / "assets" / "llamafactory-env" / "pyvenv.cfg").is_file())

    def test_a_failed_english_run_does_not_reach_the_localized_run(self):
        # A clone interrupted half way leaves a non-empty folder.
        (self.english / "assets" / "LlamaFactory" / ".git").mkdir(parents=True)
        path, _ = self._materialize()
        self.assertFalse((path / "assets" / "LlamaFactory").exists())

    def test_runner_patches_to_tracked_files_are_kept(self):
        # setup-playbook rewrites README timeouts in place, without committing.
        (self.english / "assets" / "config.yaml").write_text("patched", encoding="utf-8")
        path, _ = self._materialize()
        self.assertEqual((path / "assets" / "config.yaml").read_text(encoding="utf-8"), "patched")

    def test_each_localized_run_starts_clean(self):
        # localized -> localized: a run's own output stays in its temporary copy.
        first, _ = self._materialize()
        (first / "assets" / "LlamaFactory").mkdir()
        self._english_run_leftovers()
        second, _ = self._materialize()
        self.assertFalse((second / "assets" / "LlamaFactory").exists())
        self.assertNotEqual(first, second)

    def test_localized_run_leaves_english_untouched(self):
        # localized -> English: the localized copy never writes to the checkout.
        path, _ = self._materialize()
        (path / "assets" / "LlamaFactory").mkdir()
        self.assertFalse((self.english / "assets" / "LlamaFactory").exists())
        status = self._git("status", "--porcelain")
        self.assertEqual(status, "")

    def test_without_git_the_whole_folder_is_copied(self):
        self._english_run_leftovers()
        (self.root / ".git").rename(self.root / "not-a-git-dir")
        path, out = self._materialize()
        self.assertTrue((path / "assets" / "config.yaml").is_file())
        self.assertTrue((path / "assets" / "LlamaFactory").is_dir())
        # The leak is back in this case, so the log has to say so.
        self.assertIn("Warning: git ls-files", out)
        self.assertIn("copying all of it", out)

    def test_safe_directory_names_the_path_as_given_and_resolved(self):
        # git checks ownership against the work tree it finds from -C, which is
        # not resolved; trusting only the resolved path misses it.
        link = Path(self._tmp.name) / "link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("cannot create a directory symlink")
        with mock.patch.object(rpt.subprocess, "run", wraps=subprocess.run) as run:
            self.assertIn("supplemental/pb/README.md", rpt._git_paths(link / "playbooks", link))
        argv = run.call_args.args[0]
        self.assertIn(f"safe.directory={link.absolute().as_posix()}", argv)
        self.assertIn(f"safe.directory={self.root.resolve().as_posix()}", argv)

    def test_strict_overlay_copies_no_english_files(self):
        dest = Path(tempfile.mkdtemp(dir=self._tmp.name))
        path = rpt.materialize_localized_playbook(
            "zh-CN", "pb", dest, localized_only=True, repo_root=self.root)
        self.assertEqual(sorted(p.name for p in path.iterdir()), ["README.md"])

    def test_inherited_git_location_is_ignored(self):
        # Inside a git hook GIT_DIR names another repository (here: none).
        self._english_run_leftovers()
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.root / "elsewhere"),
                                                   "GIT_INDEX_FILE": "elsewhere"}):
            path, _ = self._materialize()
        self.assertFalse((path / "assets" / "LlamaFactory").exists())
        self.assertEqual((path / "playbook.json").read_text(encoding="utf-8"), "{}")

    def test_unprintable_leftover_name_does_not_fail_the_run(self):
        # A name that is not UTF-8 decodes to lone surrogates; logging it is not fatal.
        try:
            with open(os.path.join(os.fsencode(self.english / "assets"), b"r\xe9sum\xe9.bin"), "wb") as f:
                f.write(b"x")
        except OSError:
            self.skipTest("file system rejects non-UTF-8 names")
        dest = Path(tempfile.mkdtemp(dir=self._tmp.name))
        raw = io.BytesIO()
        strict_stdout = io.TextIOWrapper(raw, encoding="utf-8", errors="strict")
        with contextlib.redirect_stdout(strict_stdout):
            path = rpt.materialize_localized_playbook(
                "zh-CN", "pb", dest, localized_only=False, repo_root=self.root)
            strict_stdout.flush()
        self.assertIn(b"\\udce9", raw.getvalue())
        self.assertEqual((path / "playbook.json").read_text(encoding="utf-8"), "{}")


if __name__ == "__main__":
    unittest.main()
