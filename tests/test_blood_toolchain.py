"""Test toolchain validation without invoking a second compiler or downloading files."""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/blood_toolchain.py"
spec = importlib.util.spec_from_file_location("blood_toolchain", SCRIPT)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
    import check_sdk


class ToolchainTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_corrupt_archive_rejected_before_extraction(self):
        archive = self.root / "archive"
        archive.write_bytes(b"invalid")
        target = self.root / "toolchain"
        with self.assertRaisesRegex(ValueError, "checksum"):
            tool.unpack(archive, target, tool.pin())
        self.assertFalse(target.exists())

    def test_existing_installation_never_replaced_or_executed(self):
        binary = self.root / "blood"
        binary.write_bytes(b"wrong compiler")
        with self.assertRaisesRegex(ValueError, "distribution contents"):
            tool.install(self.root, tool.pin())
        self.assertEqual(binary.read_bytes(), b"wrong compiler")

    def test_version_probe_ignores_inherited_toolchain_selection(self):
        version = tool.pin()
        release = self.root / ".blood/toolchains" / f"v{version}"
        release.mkdir(parents=True)
        exe = release / "blood"
        exe.write_text(
            "#!/bin/sh\n"
            'test "$1" = --version || exit 1\n'
            'test "$BLOOD_TOOLCHAIN" = local || exit 2\n'
            'test -z "$BLOOD_TOOLCHAIN_REPO" || exit 3\n'
            f"echo 'blood {version} (probe)'\n"
        )
        exe.chmod(0o755)
        with (
            patch.dict(
                os.environ,
                HOME=str(self.root),
                BLOOD_TOOLCHAIN="0.0.29",
                BLOOD_TOOLCHAIN_REPO="example/other",
            ),
            patch("sys.argv", [str(SCRIPT), "doctor"]),
            patch.object(tool, "verify_release") as verify,
            patch.object(tool, "LOCAL_SKILL", self.root / "absent"),
            patch.object(tool, "llvm"),
            patch("builtins.print"),
        ):
            tool.main()
            verify.assert_called_once_with(release, version)

    def test_skill_fallback_and_refusal_to_replace_drift(self):
        source = self.root / "share/skill"
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text("official\n")
        (source / ".version").write_text(tool.pin() + "\n")
        (self.root / "LICENSE").write_text("license\n")
        dest = self.root / ".agents/skills/blood"
        self.assertEqual(tool.skill(self.root, dest), source)
        self.assertEqual(tool.skill(self.root, dest, sync=True), dest)
        self.assertEqual((dest / "LICENSE").read_text(), "license\n")
        (dest / ".version").write_text("old\n")
        with self.assertRaisesRegex(ValueError, "stale local"):
            tool.skill(self.root, dest, sync=True)
        self.assertEqual((dest / ".version").read_text(), "old\n")

    def test_windows_build_keeps_sdk_paths_and_isolates_credentials_and_caches(self):
        paths = {"SystemRoot": "system", "INCLUDE": "headers", "LIB": "libraries", "LIBPATH": "sdk"}
        with (
            patch.object(tool, "WINDOWS", True),
            patch.dict(
                os.environ,
                PATH="bin",
                USERPROFILE="real-home",
                BLOOD_TOOLCHAIN="0.0.29",
                IotHubConnectionString="unused",
                HTTPS_PROXY="unused",
                clear=True,
                **paths,
            ),
        ):
            env = tool.build_env(self.root, self.root / "llvm/clang.exe")
            self.assertEqual({key: env[key] for key in paths}, paths)
            for key in ("HOME", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP"):
                self.assertEqual(env[key], str(self.root))
            self.assertEqual(env["BLOOD_TOOLCHAIN"], "local")
            self.assertNotIn("IotHubConnectionString", env)
            self.assertNotIn("HTTPS_PROXY", env)
            del os.environ["LIB"]
            with self.assertRaisesRegex(ValueError, "developer shell"):
                tool.build_env(self.root, self.root / "llvm/clang.exe")

    def test_windows_consumer_only_accepts_a_short_name_for_the_fixture(self):
        repo = self.root / "temporary files"
        repo.mkdir()
        alias = self.root / "TEMPOR~1"
        alias.symlink_to(repo, target_is_directory=True)

        def short_name(path, buffer, size):
            self.assertEqual(path, str(repo))
            buffer.value = str(alias)
            return len(buffer.value)

        with (
            patch.object(check_sdk.tool, "WINDOWS", True),
            patch("ctypes.windll", create=True) as windows,
        ):
            query = windows.kernel32.GetShortPathNameW
            query.side_effect = short_name
            self.assertEqual(check_sdk.local_git_url(repo), alias.as_uri())
            alias.unlink()
            alias.mkdir()
            with self.assertRaisesRegex(ValueError, "TMP and TEMP"):
                check_sdk.local_git_url(repo)
            query.side_effect = None
            query.return_value = 0
            with self.assertRaisesRegex(ValueError, "TMP and TEMP"):
                check_sdk.local_git_url(repo)

    def test_skill_sync_refuses_redirected_directory(self):
        (self.root / "external").mkdir()
        (self.root / ".agents").symlink_to(self.root / "external", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            tool.skill(self.root, self.root / ".agents/skills/blood", sync=True)
        self.assertFalse((self.root / "external/skills").exists())

    def test_unsafe_clang_and_wrong_linker_rejected(self):
        cc = self.root / "clang"
        cc.touch(mode=0o755)
        cc.with_name("ld.lld").touch(mode=0o755)
        for version, ld in (("23.1.0", "23"), ("23.1.5", "23"), ("23.1.6", "23"), ("18.1.8", "17")):
            with (
                self.subTest(version=version),
                patch.dict(os.environ, {"BLOOD_CC": str(cc)}),
                patch.object(
                    tool, "run", side_effect=[f"clang version {version}", f"LLD {ld}.1.0"]
                ),
                self.assertRaisesRegex(ValueError, "BLOOD_CC"),
            ):
                tool.llvm()

    def test_empty_cached_skipped_malformed_and_warning_results(self):
        check = {"ok": True, "diagnostics": []}
        lint = {"count": 0, "errors": 0, "warnings": 0, "advice": 0, "findings": []}
        tests = {
            "ok": True,
            "picked": 1,
            "passed": 1,
            "executed": 1,
            "failed": 0,
            "skipped": 0,
            "refused": 0,
            "cached": 0,
            "omitted": 0,
            "exit_code": 0,
            "target": "x86_64-unknown-linux-gnu",
        }
        tool.verify_results(check, lint, tests)
        with patch.object(tool, "TARGET", "x86_64-pc-windows-msvc"):
            with self.assertRaises(ValueError):
                tool.verify_results(check, lint, tests)
            tool.verify_results(check, lint, {**tests, "target": tool.TARGET})
        for obj, field, bad in (
            (tests, "picked", 0),
            (tests, "executed", False),
            (tests, "passed", True),
            (tests, "cached", 1),
            (tests, "skipped", 1),
            (tests, "refused", 1),
            (tests, "omitted", 1),
            (tests, "target", "unexpected"),
            (check, "diagnostics", ["diagnostic"]),
            (lint, "advice", 1),
            (lint, "warnings", 1),
            (lint, "findings", [{}]),
        ):
            with (
                self.subTest(field=field),
                patch.dict(obj, {field: bad}),
                self.assertRaises(ValueError),
            ):
                tool.verify_results(check, lint, tests)
        with self.assertRaises(ValueError):
            tool.verify_results(check, lint, {})
