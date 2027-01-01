"""Offline checks for provenance, archive membership and staged notices."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import inventory as inv
    import native


class InventoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_reviewed_catalog_covers_the_actual_library_selection(self):
        catalog = native.pins()
        self.assertEqual(len(catalog["sources"]), 14)
        self.assertIn("umqtt", catalog["sources"]["umqtt"]["archives"])
        self.assertFalse(catalog["sources"]["uamqp"]["archives"])
        catalog["sources"]["umqtt"]["archives"].clear()
        changed = self.root / "pins.json"
        changed.write_text(json.dumps(catalog))
        with patch.object(native, "CATALOG", changed), self.assertRaisesRegex(ValueError, "source"):
            native.pins()

    def test_unexpected_gitlink_or_origin_is_rejected(self):
        revision = "a" * 40
        source = {"revision": revision, "origin": "https://example.invalid/expected"}
        config = self.root / ".gitmodules"
        config.write_text('[submodule "one"]\npath=one\nurl=https://example.invalid/expected\n')
        with (
            patch.object(native, "pins", return_value={"sources": {"one": source}}),
            patch.object(
                native.subprocess, "check_output", return_value=f"160000 commit {revision}\tone\n"
            ) as listing,
        ):
            native.verify_sources(self.root)
            listing.return_value = listing.return_value.replace(revision, "b" * 40)
            with self.assertRaises(ValueError):
                native.verify_sources(self.root)
            listing.return_value = listing.return_value.replace("b" * 40, revision)
            config.write_text(config.read_text().replace("expected", "different"))
            with self.assertRaises(ValueError):
                native.verify_sources(self.root)

    def test_changed_notice_and_missing_notice(self):
        path = self.root / "thirdpartynotice.txt"
        path.write_bytes(b"original")
        info = {"sources": {}, "third_party_notice_sha256": inv.digest(b"original")}
        with patch.object(native, "pins", return_value=info):
            native.notices(self.root)
            path.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                native.notices(self.root)
            path.unlink()
            with self.assertRaises(ValueError):
                native.notices(self.root)

    def test_duplicate_archive_names_require_both_contents(self):
        def member(name, data):
            path = self.root / data / name
            path.parent.mkdir()
            path.write_text(data)
            return path

        def archive(path, members):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            subprocess.run(["ar", "qc", path, *members], check=True)

        one, two = member("same.o", "one"), member("same.o", "two")
        local = [member("edge.o", "edge"), member("invoke.o", "invoke")]
        target = self.root / "lib" / inv.ARCHIVE
        archive(self.root / "sdk/lib/libfixture.a", [one, two])
        with patch.object(native, "LIBRARIES", ("fixture",)):
            archive(target, [two, one, *local])
            self.assertEqual(len(inv.archive_evidence(self.root)["members"]), 4)
            for bad in ([one, *local], [one, one, *local], [two, one, local[0]]):
                archive(target, bad)
                with self.assertRaises(ValueError):
                    inv.archive_evidence(self.root)

    def test_staged_content_is_exact(self):
        files = {
            "LICENSE": b"project",
            "THIRD-PARTY-NOTICES/native/LICENSE": b"upstream",
            "DEPENDENCIES.json": b"{}",
        }
        folder = self.root / "stage"
        inv.stage(folder, files)
        inv.verify(folder, files)
        with self.assertRaises(ValueError):
            inv.stage(folder, files)
        for name in files:
            path = folder / name
            path.unlink()
            with self.assertRaises(ValueError):
                inv.verify(folder, files)
            path.write_bytes(files[name])
        (folder / "other").write_bytes(b"extra")
        with self.assertRaises(ValueError):
            inv.verify(folder, files)

    def test_unresolved_or_unrepresentable_elf_dependency_is_rejected(self):
        with patch.object(inv, "output", return_value="(NEEDED) Shared library: [libfixture.so.1]"):
            with self.assertRaisesRegex(ValueError, "unresolved"):
                inv.resolve_elf(self.root / "unused")
        with patch.object(inv, "output", return_value="(NEEDED) Shared library: [/private/lib.so]"):
            with self.assertRaisesRegex(ValueError, "invalid dynamic"):
                inv.needed(self.root / "unused")

    def test_stale_image_label_cannot_start_a_container(self):
        image = dict(
            Os="linux",
            Architecture="amd64",
            Config={"User": "10001:10001", "Labels": {inv.REVISION: "old"}},
        )
        with patch.object(inv, "output", return_value=json.dumps([image])) as command:
            with self.assertRaisesRegex(ValueError, "revision"):
                inv.image_evidence("candidate", "new", {})
            command.assert_called_once()
