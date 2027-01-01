"""Use synthetic local prefixes and canonical Blood lock entries without network access."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import check_adapter as check
    import install_adapter as installer
    import native


class InstalledAdapterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.prefix = Path(folder.name)
        self.revision = "a" * 40
        self.archive = self.prefix / "lib" / check.ARCHIVE
        self.archive.parent.mkdir()
        self.archive.write_bytes(b"fixture")
        self.info = {
            "revision": self.revision,
            "version": "0.1.0",
            "abi": 3,
            "target": "x86_64-unknown-linux-gnu",
            "azure_c_revision": native.REVISION,
            "native_build": native.STAMP.strip(),
            "blood": "0.0.30",
            "archive_sha256": check.digest(self.archive),
        }
        self.manifest = self.prefix / "adapter.json"
        self.manifest.write_text(json.dumps(self.info))
        self.lock = self.prefix / "package.lock"
        self.entry = f'''LockedDep {{
      name: "azure_iot"
      url: "{check.PUBLIC_URL}"
      version: "0.1.0"
      commit: "{self.revision}"
      path: "lib"
      caps: [.Env]
      allow_ffi: true
    }}'''
        self.lock.write_text(self.entry)

    def verify(self):
        return check.verify(self.prefix, self.revision, lock=self.lock)

    def test_lock_must_match_the_same_package(self):
        other = self.entry.replace('"azure_iot"', '"other"')
        for field, replacement in [
            (self.revision, "b" * 40),
            (check.PUBLIC_URL, "file:///other"),
            ("0.1.0", "0.1.1"),
            ('"lib"', '"wrong"'),
            ("true", "false"),
            (".Env", ".Fs"),
        ]:
            self.lock.write_text(self.entry.replace(field, replacement) + "\n" + other)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "azure_iot"):
                self.verify()
        self.lock.write_text(self.entry + "\n" + self.entry)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.verify()
        self.lock.write_text(other + "\n" + self.entry)
        self.assertEqual(self.verify(), self.info)

    def test_wrong_identity_or_platform(self):
        for key, value in [
            ("revision", "b" * 40),
            ("abi", 2),
            ("target", "aarch64-unknown-linux-gnu"),
            ("azure_c_revision", "c" * 40),
            ("native_build", "obsolete"),
        ]:
            self.manifest.write_text(json.dumps({**self.info, key: value}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()
        self.manifest.write_text(json.dumps(self.info))
        with (
            patch.object(check.platform, "machine", return_value="aarch64"),
            self.assertRaisesRegex(ValueError, "Linux AMD64"),
        ):
            self.verify()
        self.assertEqual(self.verify(), self.info)

    def test_missing_changed_and_shadow_libraries(self):
        self.archive.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.verify()
        self.archive.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.verify()
        self.archive.write_bytes(b"fixture")
        shadow = self.archive.with_suffix(".so")
        shadow.touch()
        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.verify()
        shadow.unlink()
        self.assertEqual(self.verify(), self.info)

    def test_standalone_checker_pins_complete_metadata(self):
        path = self.prefix / "check_adapter.py"
        path.write_text(installer.checker(self.prefix))
        command = [sys.executable, "-I", "-B", path, "--rev", self.revision, "--lock", self.lock]
        for fields in [
            {"blood": "0.0.29"},
            {"native_build": native.REVISION + " linux-amd64 obsolete"},
            {"azure_c_revision": "b" * 40, "native_build": "b" * 40 + " linux-amd64 test"},
        ]:
            self.manifest.write_text(json.dumps({**self.info, **fields}))
            result = subprocess.run(command, capture_output=True, text=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected build pins", result.stderr)
            self.assertEqual(result.stdout, "")
        self.manifest.write_text(json.dumps(self.info))
        result = subprocess.check_output(command, text=True, timeout=5)
        self.assertEqual(result.strip(), str(self.archive.parent))

    def test_repeat_install_verifies_without_replacing_existing_files(self):
        path = self.prefix / "check_adapter.py"
        path.write_text(installer.checker(self.prefix))
        with patch.object(installer, "identity", return_value=self.info):
            installer.install(self.prefix, self.revision)
            path.write_text("stale")
            with self.assertRaisesRegex(ValueError, "stale"):
                installer.install(self.prefix, self.revision)
            self.assertEqual(path.read_text(), "stale")
