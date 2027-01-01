"""Verify an installed adapter against a frozen Blood dependency before linking."""

import argparse
import hashlib
import json
import platform
import re
import sys
from pathlib import Path

PUBLIC_URL = "https://github.com/ryanceicher/azure-iot-sdk-blood.git"
# The installer pins the complete manifest in the standalone checker. This
# detects accidental drift even when two fields were edited consistently.
MANIFEST_DIGEST = ""
ABI = 3
ARCHIVE = f"libazure_iot_edge_v{ABI}.a"
TARGET = "x86_64-unknown-linux-gnu"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_target():
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise ValueError("the installed adapter requires Linux AMD64")


def check_lock(lock, revision, version, url):
    # Read the canonical 0.0.30 lockfile produced by blood pkg lock. Never
    # accept the right revision or grants on a different dependency.
    entries = re.findall(r"\bLockedDep\s*\{([^{}]*)\}", lock.read_text())
    package = [entry for entry in entries if re.search(r'(?m)^\s*name: "azure_iot"\s*$', entry)]
    if len(package) != 1:
        raise ValueError("expected exactly one locked azure_iot dependency")
    for key, value in {
        "name": "azure_iot",
        "version": version,
        "commit": revision,
        "path": "lib",
        "url": url,
    }.items():
        if re.findall(rf'(?m)^\s*{key}: "([^"]*)"\s*$', package[0]) != [value]:
            raise ValueError(f"locked azure_iot {key} mismatch")
    if not all(
        re.search(rf"(?m)^\s*{field}\s*$", package[0])
        for field in (r"caps: \[\.Env\]", "allow_ffi: true")
    ):
        raise ValueError("azure_iot requires the Env and FFI grants")


def verify(prefix, revision, *, lock=None, url=PUBLIC_URL):
    check_target()
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("supply the full 40-character source revision")
    manifest = prefix / "adapter.json"
    info = json.loads(manifest.read_text())
    if not isinstance(info, dict) or info.get("revision") != revision:
        raise ValueError("adapter revision mismatch")
    if info.get("abi") != ABI or info.get("target") != TARGET:
        raise ValueError("adapter ABI or target mismatch")
    if MANIFEST_DIGEST and digest(manifest) != MANIFEST_DIGEST:
        raise ValueError("installed manifest differs from the expected build pins")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", str(info.get("version"))):
        raise ValueError("missing adapter package version")
    if not re.fullmatch("[0-9a-f]{40}", str(info.get("azure_c_revision"))):
        raise ValueError("missing Azure C SDK revision")
    if not str(info.get("native_build")).startswith(info["azure_c_revision"] + " linux-amd64 "):
        raise ValueError("mismatched native build stamp")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", str(info.get("blood"))):
        raise ValueError("missing Blood toolchain pin")
    lib = prefix / "lib"
    archive = lib / ARCHIVE
    if lib.is_symlink() or archive.is_symlink() or not archive.is_file():
        raise ValueError(f"missing or symlinked {ARCHIVE}")
    if set(lib.iterdir()) != {archive} or digest(archive) != info.get("archive_sha256"):
        raise ValueError("unexpected library or changed adapter bytes")
    if lock is not None:
        check_lock(lock, revision, info["version"], url)
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rev", required=True)
    parser.add_argument("--lock", type=Path, default=Path("package.lock"))
    parser.add_argument("--url", default=PUBLIC_URL, help="expected Git dependency URL")
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parent
        verify(root, args.rev, lock=args.lock, url=args.url)
        print(root / "lib")
    except (OSError, ValueError) as exc:
        sys.exit(f"Adapter check failed — {exc}. Check the pin and reinstall into a fresh prefix.")
