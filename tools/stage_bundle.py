"""Stage the exact reviewed source commit without publishing, tagging or signing it."""

import argparse
import gzip
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import inventory
import publication
import verify_bundle as bundle
from verify_bundle import require

ROOT = inventory.ROOT


def git(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.check_output(
        ["git", "--no-replace-objects", "--git-dir=.git", "--work-tree=.", *args],
        cwd=ROOT,
        env=env,
        timeout=30,
    )


def project_files(revision):
    require(inventory.checkout() == revision, "candidate is not the checked-out revision")
    entries = {}
    for row in git("ls-tree", "-rz", revision).split(b"\0")[:-1]:
        metadata, path = row.decode().split("\t", 1)
        mode, kind, oid = metadata.split()
        require((mode, kind) == ("100644", "blob"), "expected ordinary source files")
        entries[path] = oid
    missing = bundle.PROJECT - entries.keys()
    require(not missing, f"missing required source inputs: {', '.join(sorted(missing))}")
    require(entries.keys() == bundle.PROJECT, "review unexpected tracked paths before staging")
    files = {}
    for name, oid in entries.items():
        path = ROOT / name
        data = git("cat-file", "blob", oid)
        # Neither assume-unchanged entries nor clean filters may hide differing source.
        require(path.resolve() == path and bundle.read_asset(path) == data, "checkout bytes differ")
        files[name] = data
    return files


def scan(files):
    publication.verify(publication.BINARY, publication.BINARY_SHA256)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        directory = root / "scan"
        directory.mkdir()
        for i, (name, data) in enumerate(files.items()):
            # Git blobs can contain intentional container paths such as /src and /root.
            # Local staging must not inject either checkout or home into generated data.
            if name not in bundle.PROJECT:
                for path in (ROOT, Path.home()):
                    require(
                        os.fsencode(path) + b"/" not in data, "local build path in distribution"
                    )
            publication.write_text_input(directory / f"{i}.txt", data)
        result = subprocess.run(
            [
                publication.BINARY,
                "dir",
                "--config",
                ROOT / "tools/gitleaks.toml",
                "--ignore-gitleaks-allow",
                "--redact=100",
                "--no-banner",
                "scan",
            ],
            cwd=root,
            env={"HOME": temp},
            capture_output=True,
            timeout=120,
        )
        require(result.returncode == 0, "distribution scan failed. Inspect the inputs privately")


def stage(output, tag, revision):
    prefix = bundle.identity(tag, revision)
    files = project_files(revision)
    extra = inventory.source_files(revision)
    require(extra["LICENSE"] == files["LICENSE"], "project license changed")
    files.update(extra)
    raw = bundle.tar_bytes(prefix, files)
    require(len(raw) <= bundle.LIMIT, "review distribution size")
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=buffer, mode="wb", mtime=0, compresslevel=9) as gz:
        gz.write(raw)
    assets = bundle.downloads(files, tag, revision, buffer.getvalue())
    require(bundle.unpack(prefix, buffer.getvalue()) == files, "archive check failed")
    scan({**files, "manifest.json": assets["manifest.json"], "SHA256SUMS": assets["SHA256SUMS"]})
    require(inventory.checkout() == revision, "checkout changed during staging")
    inventory.stage(output, assets)
    bundle.verify(output, tag, revision)
    print(f"Staged {len(files)} source files for {tag} at {revision}. No tag or signature created.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    try:
        stage(args.output, args.tag, args.revision)
    except (*bundle.ERRORS, subprocess.SubprocessError) as exc:
        sys.exit(f"Staging failed — {exc}")
