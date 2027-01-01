"""Exercise source release policy without a compiler, network or signing key."""

import gzip
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from git_fixture import GitFixture

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
    import inventory
    import native
    import stage_bundle
    import verify_bundle as bundle


class SourceTests(GitFixture):
    def test_checked_out_bytes_must_match_the_approved_commit_and_list(self):
        self.stage("source", b"original")
        head = self.commit()
        with (
            patch.object(stage_bundle, "ROOT", self.root),
            patch.object(inventory, "ROOT", self.root),
            patch.object(bundle, "PROJECT", {".gitignore", "source"}),
        ):
            self.assertEqual(stage_bundle.project_files(head)["source"], b"original")
            with self.assertRaisesRegex(ValueError, "checked-out"):
                stage_bundle.project_files("a" * 40)
            with (
                patch.object(bundle, "PROJECT", {"other"}),
                self.assertRaisesRegex(ValueError, "missing"),
            ):
                stage_bundle.project_files(head)
            with (
                patch.object(bundle, "PROJECT", {"source"}),
                self.assertRaisesRegex(ValueError, "unexpected"),
            ):
                stage_bundle.project_files(head)
            (self.root / "source").write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "clean"):
                stage_bundle.project_files(head)
            self.git("update-index", "--assume-unchanged", "source")
            with self.assertRaisesRegex(ValueError, "bytes"):
                stage_bundle.project_files(head)


class BundleFixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.tag = "v0.1.0"
        self.rev = "c" * 40
        self.prefix = bundle.identity(self.tag, self.rev)
        self.files = dict.fromkeys(bundle.FILES, b"fixture\n")
        for path in (
            "lib/package.blood",
            "workspace.blood",
            "tools/native-pins.json",
            "tools/verify_bundle.py",
        ):
            self.files[path] = (ROOT / path).read_bytes()
        self.files["CHANGELOG.md"] = b"## v0.1.0 (unreleased)\n"
        self.deps = dict(
            format=1,
            project="azure_iot",
            version="0.1.0",
            revision=self.rev,
            blood=dict(version="0.0.30"),
            native=dict(
                abi=3,
                archive=inventory.ARCHIVE,
                stamp=native.STAMP.strip(),
                inputs_sha256=native.inputs_digest(),
                sources=native.pins()["sources"],
            ),
            notices={name: bundle.digest(self.files[name]) for name in bundle.NOTICES},
        )
        self.files["DEPENDENCIES.json"] = bundle.encode(self.deps)

    def stage(self, name):
        folder = self.root / name
        source = {p: self.files[p] for p in bundle.PROJECT}
        extra = {p: self.files[p] for p in bundle.NOTICES | {"DEPENDENCIES.json"}}
        with (
            patch.object(stage_bundle, "project_files", return_value=source),
            patch.object(inventory, "source_files", return_value=extra),
            patch.object(inventory, "checkout", return_value=self.rev),
            patch.object(stage_bundle, "scan") as scanner,
        ):
            stage_bundle.stage(folder, self.tag, self.rev)
            scanner.assert_called_once()
        return folder


class BundleTests(BundleFixture):
    def test_staging_twice_and_independent_offline_extraction(self):
        one, two = self.stage("first"), self.stage("second")
        self.assertEqual(inventory.installed_files(one), inventory.installed_files(two))
        self.assertEqual(bundle.verify(one, self.tag, self.rev), self.files)
        with self.assertRaises(ValueError):
            self.stage("first")
        out = self.root / "pristine"
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "verify_bundle.py",
                "--tag",
                self.tag,
                "--revision",
                self.rev,
                "--extract",
                out,
            ],
            cwd=two,
            env={},
            check=True,
            capture_output=True,
        )
        self.assertEqual(inventory.installed_files(out), self.files)
        with self.assertRaises(ValueError):
            bundle.extract(out, self.files)
        self.assertEqual(json.loads((one / "manifest.json").read_bytes())["revision"], self.rev)

    def test_missing_changed_and_extra_assets(self):
        folder = self.stage("assets")
        for path in list(folder.iterdir()):
            with self.subTest(asset=path.name):
                original = path.read_bytes()
                path.unlink()
                with self.assertRaises(ValueError):
                    bundle.verify(folder, self.tag, self.rev)
                path.write_bytes(original + b"changed")
                with self.assertRaises(bundle.ERRORS):
                    bundle.verify(folder, self.tag, self.rev)
                path.write_bytes(original)
        with self.assertRaises(ValueError):
            bundle.verify(folder, self.tag, "a" * 40)
        (folder / "surprise").touch()
        with self.assertRaises(ValueError):
            bundle.verify(folder, self.tag, self.rev)

    def test_tag_and_version_must_agree_with_source_and_inventory(self):
        for tag in ("../v0.1.0", "v0.1.00", "v1", "0.1.0"):
            with self.assertRaises(ValueError):
                bundle.identity(tag, self.rev)
        with self.assertRaises(ValueError):
            bundle.metadata(self.files, "v0.2.0", self.rev)
        for name in ("CHANGELOG.md", "LICENSE", "lib/package.blood", "workspace.blood"):
            with patch.dict(self.files, {name: b"changed"}), self.assertRaises(ValueError):
                bundle.metadata(self.files, self.tag, self.rev)
        for field in ("abi", "sources"):
            with patch.dict(self.deps["native"], {field: {}}):
                self.files["DEPENDENCIES.json"] = bundle.encode(self.deps)
                with self.assertRaises(ValueError):
                    bundle.metadata(self.files, self.tag, self.rev)

    def test_container_paths_are_source_but_not_generated_metadata(self):
        with (
            patch.object(stage_bundle, "ROOT", Path("/src")),
            patch.object(Path, "home", return_value=Path("/root")),
            patch.object(stage_bundle.publication, "verify"),
            patch.object(stage_bundle.subprocess, "run") as scanner,
        ):
            scanner.return_value.returncode = 0
            stage_bundle.scan({"Containerfile": b"COPY /src/app /root/app\n"})
            scanner.assert_called_once()
            for value in (b"/root/local", b"/src/checkout"):
                with self.assertRaisesRegex(ValueError, "local build path"):
                    stage_bundle.scan({"manifest.json": value})

    def test_gzip_rejects_filename_and_timestamp(self):
        raw = bundle.tar_bytes(self.prefix, self.files)
        for filename, time in (("", 1), ("private-build", 0)):
            data = io.BytesIO()
            with gzip.GzipFile(filename=filename, mode="wb", fileobj=data, mtime=time) as stream:
                stream.write(raw)
            with self.assertRaisesRegex(ValueError, "gzip header"):
                bundle.unpack(self.prefix, data.getvalue())

    def test_no_hidden_entries_links_or_noncanonical_metadata(self):
        raw = bundle.tar_bytes(self.prefix, self.files)
        header = tarfile.TarInfo.frombuf(raw[:512], "utf-8", "strict")
        for field, value in (
            ("name", "../escape"),
            ("name", "/absolute"),
            ("type", tarfile.SYMTYPE),
            ("type", tarfile.LNKTYPE),
            ("type", tarfile.XHDTYPE),
            ("mtime", 42),
            ("mode", 0o755),
        ):
            with patch.object(header, field, value), self.assertRaises(ValueError):
                bundle.unpack(self.prefix, gzip.compress(header.tobuf() + raw[512:], mtime=0))
        for changed in (raw[:-512], raw + raw, raw[:512] + raw):
            with self.assertRaises(bundle.ERRORS):
                bundle.unpack(self.prefix, gzip.compress(changed, mtime=0))
        with self.assertRaises(ValueError):
            bundle.unpack(
                self.prefix, gzip.compress(raw, mtime=0) + gzip.compress(b"more", mtime=0)
            )
        with patch.object(bundle, "LIMIT", len(raw) - 1), self.assertRaises(ValueError):
            bundle.unpack(self.prefix, gzip.compress(raw, mtime=0))
