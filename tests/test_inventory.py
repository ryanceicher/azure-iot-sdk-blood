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

    def test_cached_prefix_is_bound_to_catalog_and_build_options(self):
        (self.root / "revision").write_text(native.STAMP)
        lib = self.root / "lib"
        lib.mkdir()
        for name in native.LIBRARIES:
            (lib / f"lib{name}.a").touch()
        with patch.object(native, "SDK", self.root), patch.object(native, "notices"):
            with self.assertRaisesRegex(ValueError, "inputs changed"):
                native.setup()
            (self.root / "inputs.sha256").write_text(native.inputs_digest() + "\n")
            native.setup()
            for field in ("origin", "revision"):
                catalog = native.pins()
                catalog["sources"]["umqtt"][field] += "-changed"
                with (
                    patch.object(native, "pins", return_value=catalog),
                    self.assertRaisesRegex(ValueError, "inputs changed"),
                ):
                    native.setup()
            with (
                patch.object(native, "BUILD_OPTIONS", (*native.BUILD_OPTIONS, "-DNEW=ON")),
                self.assertRaisesRegex(ValueError, "inputs changed"),
            ):
                native.setup()
            native.setup()

    def test_windows_prefix_binds_dependency_baseline_and_logging_patches(self):
        manifest = self.root / "vcpkg.json"
        manifest.write_bytes(native.MANIFEST.read_bytes())
        logging_patch = self.root / "azure-sdk.patch"
        logging_patch.write_bytes(native.WINDOWS_PATCHES["."].read_bytes())
        with (
            patch.object(native, "WINDOWS", True),
            patch.object(native, "MANIFEST", manifest),
            patch.dict(native.WINDOWS_PATCHES, {".": logging_patch}),
            patch.object(native, "SDK", self.root / "sdk"),
            patch.object(native, "DEPS", self.root / "dependencies"),
            patch.object(native, "notices"),
        ):
            for archive in native.archives():
                archive.parent.mkdir(parents=True, exist_ok=True)
                archive.touch()
            (native.SDK / "revision").write_text(native.STAMP)
            (native.SDK / "inputs.sha256").write_text(native.inputs_digest() + "\n")
            native.verify()
            manifest.write_text('{"builtin-baseline":"different"}')
            with self.assertRaisesRegex(ValueError, "inputs changed"):
                native.verify()
            manifest.write_bytes((native.ROOT / "tools/windows/vcpkg.json").read_bytes())
            (native.DEPS / "lib/libcurl.lib").unlink()
            with self.assertRaisesRegex(ValueError, "missing .*libcurl.lib"):
                native.verify()
            logging_patch.write_text("changed")
            with self.assertRaisesRegex(ValueError, "inputs changed"):
                native.verify()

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

    def test_dynamic_loader_and_transitive_inputs(self):
        listing = (
            "linux-vdso.so.1 (0x0)\n"
            "liba.so => /usr/lib/liba.so (0x01)\n"
            "libb.so => /usr/lib/libb.so (0x02)\n"
            "/lib64/ld-linux.so (0x03)"
        )
        sections = {
            "example": ["liba.so"],
            "liba.so": ["libb.so"],
            "libb.so": ["ld-linux.so"],
            "ld-linux.so": [],
        }

        def inspect(tool, *args):
            if tool == "ldd":
                return listing
            if args[0] == "-l":
                return "[Requesting program interpreter: /lib64/ld-linux.so]"
            return "\n".join(f"(NEEDED) Shared library: [{v}]" for v in sections[args[1].name])

        with (
            patch.object(inv, "output", inspect),
            patch.object(inv.blood, "digest", return_value=b"a"),
        ):
            binary = inv.resolve_elf(Path("example"))
            self.assertEqual(binary["interpreter"], "ld-linux.so")
            self.assertEqual(binary["links"]["liba.so"], ["libb.so"])
            sections["liba.so"] = []
            with self.assertRaisesRegex(ValueError, "unexplained"):
                inv.resolve_elf(Path("example"))
            sections["liba.so"] = ["absent.so"]
            with self.assertRaisesRegex(ValueError, "unresolved"):
                inv.resolve_elf(Path("example"))

    def test_sbom_separates_host_libraries_from_image_packages(self):
        manifest = dict(
            version="0.1.0",
            revision="f" * 40,
            blood=dict(version="0.0.30", archive_sha256="a" * 64),
            native=dict(sources=native.pins()["sources"]),
        )
        sums = dict(sha256="c" * 64)
        audit = dict(
            archive=dict(inputs=dict.fromkeys(native.LIBRARIES, sums), **sums),
            binaries=dict(
                example=dict(
                    needed=["a"],
                    interpreter="loader",
                    links={"a": ["b"], "b": [], "loader": []},
                    resolved=dict.fromkeys(("a", "b", "loader"), "b" * 64),
                    **sums,
                )
            ),
            image=dict(
                digest="sha256:" + "d" * 64,
                packages=[dict(name="p", architecture="amd64", version="1")],
                binaries=dict(example=dict(resolved={"x": "p:amd64", "y": "p:amd64"}, **sums)),
            ),
        )
        bom = inv.cyclonedx(manifest, audit)
        links = {item["ref"]: item["dependsOn"] for item in bom["dependencies"]}
        refs = {c["bom-ref"] for c in bom["components"]}

        def reachable(start):
            found = set()
            pending = [start]
            while pending:
                node = pending.pop()
                if node not in found:
                    pending.extend(links.get(node, []))
                    found.add(node)
            return found

        host = reachable("host:example")
        image = reachable("image:example")
        self.assertEqual(reachable("project"), refs | {"project"})
        self.assertTrue({"adapter", "system:a", "system:b", "system:loader"} <= host - image)
        self.assertIn("deb:p:amd64", image - host)
        self.assertTrue({"blood", "source:umqtt"} <= host & image)
        self.assertEqual(links["image:example"].count("deb:p:amd64"), 1)
