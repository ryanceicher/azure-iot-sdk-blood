"""Scan the index or incoming commits with a trusted, pinned policy."""

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from repo import MAX_BYTES, git, index_entries, staged_paths

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / ".venv/tools/bin/gitleaks"
VERSION = "8.30.1"
ARCHIVE_SHA256 = "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
BINARY_SHA256 = "88f91962aa2f93ac6ab281d553b9e125f5197bbbce38f9f2437f7299c32e5509"


def verify(path: Path, expected: str):
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"missing or incorrect {path.name} digest. Run make setup-tools")


def install():
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise ValueError("the pinned scanner requires Linux AMD64")
    url = f"https://github.com/gitleaks/gitleaks/releases/download/v{VERSION}/gitleaks_{VERSION}_linux_x64.tar.gz"
    BINARY.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BINARY.parent) as directory:
        archive = Path(directory) / "gitleaks.tar.gz"
        with urllib.request.urlopen(url, timeout=60) as response:
            archive.write_bytes(response.read())
        verify(archive, ARCHIVE_SHA256)
        binary = Path(directory) / "gitleaks"
        with tarfile.open(archive) as release:
            binary.write_bytes(release.extractfile("gitleaks").read())
        verify(binary, BINARY_SHA256)
        binary.chmod(0o755)
        binary.replace(BINARY)
    print(f"Verified and installed Gitleaks {VERSION} for Linux AMD64.")


def outgoing(tips, bases):
    for oid in tips + bases:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            raise ValueError("supply full Git object IDs for tips and bases")
        if git("cat-file", "-t", oid).strip() != b"commit":
            raise ValueError("only commit IDs can define the publication range")
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("fetch complete history before checking outgoing commits")
    return git("rev-list", "--reverse", *tips, "--not", *bases, "--").decode().splitlines()


def write_text_input(path, data):
    # Gitleaks applies MIME sniffing before its text rules, even to .txt files.
    # Give each opaque copy a neutral first line so a document header cannot hide text.
    if b"\0" in data:
        raise ValueError("binary content cannot be scanned. Keep build output in dist/")
    data.decode("utf-8")
    path.write_bytes(b"Source text\n" + data)


def policy_inputs(directory, paths):
    # Local checks read both inputs from the same index as the files being
    # scanned. Incoming history uses the separate, trusted policy checkout.
    if paths is None:
        return ROOT
    target = directory / "policy"
    (target / "tools").mkdir(parents=True)
    for name in (".gitignore", "tools/gitleaks.toml"):
        if name.encode() not in paths:
            raise ValueError(f"stage {name} before checking for publication")
        (target / name).write_bytes(git("cat-file", "blob", ":" + name))
    return target


def snapshot(directory, revision, seen, paths, policy):
    """Read blobs, never paths from an untrusted tree. Deduplicate across commits."""
    location = revision or "index"
    env = os.environ.copy()
    if revision:
        env["GIT_INDEX_FILE"] = str(directory / "index")
        git("read-tree", revision, env=env)
        message = git("show", "-s", "--format=%B", revision, "--")
        write_text_input(directory / "scan" / f"{revision}.message.txt", message)
    ignored = git(
        f"--work-tree={directory / 'empty'}",
        "ls-files",
        "-zci",
        f"--exclude-from={policy / '.gitignore'}",
        env=env,
    ).split(b"\0")[:-1]
    if any(paths is None or path in paths for path in ignored):
        raise ValueError(f"{location} contains ignored output. Remove it from the changes")
    for path, mode, oid, size, stage in index_entries(env):
        if paths is not None and path not in paths:
            continue
        if stage != "0" or mode not in ("100644", "100755") or int(size) > MAX_BYTES:
            raise ValueError(
                f"{location} contains an unscannable entry. Keep regular sources under 1 MiB"
            )
        if oid not in seen:
            data = git("cat-file", "blob", oid)
            write_text_input(directory / "scan" / f"{oid}.txt", data)
            seen[oid] = location


def scan(revisions):
    verify(BINARY, BINARY_SHA256)
    with tempfile.TemporaryDirectory(prefix="publication-") as temp:
        directory = Path(temp)
        (directory / "empty").mkdir()
        (directory / "scan").mkdir()
        paths = staged_paths() if revisions == [None] else None
        policy = policy_inputs(directory, paths)
        seen = {}
        for revision in revisions:
            snapshot(directory, revision, seen, paths, policy)
        # Use opaque names, no contributor-controlled ignores, and no raw scanner output.
        result = subprocess.run(
            [
                BINARY,
                "dir",
                "--config",
                policy / "tools/gitleaks.toml",
                "--ignore-gitleaks-allow",
                "--no-banner",
                "--no-color",
                "--redact=100",
                "--report-format=json",
                "--report-path=-",
                "--exit-code=23",
                "scan",
            ],
            cwd=directory,
            env={"HOME": temp},
            capture_output=True,
            timeout=120,
        )
        if result.returncode == 23:
            finding = json.loads(result.stdout)[0]
            oid = Path(finding["File"]).name.split(".")[0]
            if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid):
                raise ValueError(
                    "possible secret in publication. Review the staged files and history"
                )
            where = f"blob {oid} in {seen[oid]}" if oid in seen else f"commit message {oid}"
            raise ValueError(f"possible secret in {where}. Remove it from all affected commits")
        if result.returncode:
            raise ValueError("scanner failed. Verify the installation and policy")
        print(f"Scanned {len(seen)} unique blobs in {len(revisions)} checked trees.")


def main():
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("run from the repository root")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup")
    commands.add_parser("index")
    history = commands.add_parser("history")
    history.add_argument("--tip", action="append", required=True)
    history.add_argument("--base", action="append", default=[])
    args = parser.parse_args()
    if args.command == "setup":
        install()
    elif args.command == "index":
        scan([None])
    else:
        scan(outgoing(args.tip, args.base))


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        json.JSONDecodeError,
        KeyError,
        IndexError,
    ):
        sys.exit(
            "Publication check failed. Verify the Git objects, UTF-8 sources and scanner setup"
        )
    except ValueError as exc:
        sys.exit(f"Publication check failed — {exc}")
