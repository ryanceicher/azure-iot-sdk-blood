"""Install the adapter from one clean Git revision into an isolated user prefix."""

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import blood_toolchain as tool
import native
from check_adapter import ABI, ARCHIVE, TARGET, check_target, digest, verify

ROOT = Path(__file__).resolve().parents[1]


def build_environment():
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def identity(revision):
    check_target()
    env = build_environment()

    def git(*args):
        return subprocess.check_output(["git", "--git-dir=.git", *args], cwd=ROOT, env=env)

    if (
        not re.fullmatch("[0-9a-f]{40}", revision)
        or git("rev-parse", "HEAD").strip() != revision.encode()
    ):
        raise ValueError("check out the requested full Git revision first")
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("use a clean checkout for installation")
    manifest = (ROOT / "lib/package.blood").read_text()
    versions = re.findall(r'^\s*version: "(\d+\.\d+\.\d+)"\s*$', manifest, re.M)
    if len(versions) != 1 or f'"azure_iot_edge_v{ABI}"' not in manifest:
        raise ValueError("check package version and native ABI in lib/package.blood")
    return {
        "revision": revision,
        "version": versions[0],
        "abi": ABI,
        "target": TARGET,
        "blood": tool.pin(),
        "azure_c_revision": native.REVISION,
        "native_build": native.STAMP.strip(),
    }


def prerequisites():
    for program in ["git", "make", "cmake", "ar", os.environ.get("CC", "cc"), "curl-config"]:
        if not shutil.which(program):
            raise ValueError(f"missing {program}. See the native prerequisites in CONTRIBUTING.md")

    def curl(flag):
        return subprocess.check_output(["curl-config", flag], text=True).strip()

    if (
        int(curl("--vernum"), 16) < 0x074D00
        or "OpenSSL" not in curl("--ssl-backends")
        or not {"AsynchDNS", "UnixSockets"} <= set(curl("--features").split())
    ):
        raise ValueError("use libcurl 7.77+ with OpenSSL, asynchronous DNS and Unix sockets")


def probe(archive, work):
    source = (
        "#include <stdint.h>\nextern uint32_t biot_abi(void);\n"
        f"int main(void) {{ return biot_abi() != {ABI}; }}\n"
    )
    program = work / "probe"
    subprocess.run(
        [
            os.environ.get("CC", "cc"),
            "-x",
            "c",
            "-",
            "-x",
            "none",
            archive,
            "-lcurl",
            "-lssl",
            "-lcrypto",
            "-luuid",
            "-lm",
            "-lrt",
            "-pthread",
            "-o",
            program,
        ],
        input=source,
        text=True,
        check=True,
    )
    if subprocess.run([program], env={}, timeout=10).returncode:
        raise ValueError("the freshly linked adapter failed its ABI and C SDK version probe")


def checker(prefix):
    template = (ROOT / "tools/check_adapter.py").read_text()
    marker = 'MANIFEST_DIGEST = ""'
    if template.count(marker) != 1:
        raise ValueError("invalid adapter checker template")
    return template.replace(marker, f'MANIFEST_DIGEST = "{digest(prefix / "adapter.json")}"')


def install(prefix, revision):
    info = identity(revision)
    if prefix.resolve().is_relative_to(ROOT):
        raise ValueError("choose a prefix outside the build checkout")
    if prefix.is_symlink() or ":" in str(prefix) or "\n" in str(prefix):
        raise ValueError("choose a dedicated, non-symlink prefix usable in LIBRARY_PATH")
    if prefix.exists():
        installed = verify(prefix, revision)
        if any(installed.get(key) != value for key, value in info.items()) or (
            prefix / "check_adapter.py"
        ).read_text() != checker(prefix):
            raise ValueError("stale adapter metadata or checker")
        return
    prerequisites()
    prefix.parent.mkdir(parents=True, exist_ok=True)
    # No ignored build products from the checkout can enter this build.
    with tempfile.TemporaryDirectory(dir=prefix.parent) as temp:
        build = Path(temp) / "source"
        stage = Path(temp) / "install"
        env = build_environment()
        exported = subprocess.check_output(
            ["git", "--no-replace-objects", "archive", revision], cwd=ROOT, env=env
        )
        with tarfile.open(fileobj=io.BytesIO(exported)) as files:
            files.extractall(build, filter="data")
        subprocess.run(["make", "setup-native"], cwd=build, env=env, check=True)
        (stage / "lib").mkdir(parents=True)
        archive = stage / "lib" / ARCHIVE
        shutil.copyfile(build / "dist/native/lib" / ARCHIVE, archive)
        probe(archive, build)
        shutil.copytree(build / "dist/native/sdk/licenses", stage / "licenses/azure-sdk-c")
        shutil.copyfile(build / "LICENSE", stage / "licenses/LICENSE")
        info["archive_sha256"] = digest(archive)
        (stage / "adapter.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
        (stage / "check_adapter.py").write_text(checker(stage))
        verify(stage, revision)
        stage.rename(prefix)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", required=True, type=Path)
    parser.add_argument("--rev", required=True)
    args = parser.parse_args()
    try:
        install(args.prefix.absolute(), args.rev)
        print(f"Adapter for {args.rev} verified in {args.prefix}")
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as exc:
        sys.exit(f"Adapter installation failed — {exc}. Use a fresh prefix for a rebuild.")
