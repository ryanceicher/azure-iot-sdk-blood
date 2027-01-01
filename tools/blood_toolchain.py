"""Install and exercise the pinned Blood compiler on Linux AMD64."""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_SKILL = ROOT / ".agents/skills/blood"
# Even a compiler selected by absolute path can delegate to another installation.
# Start with an explicit environment for every invocation of the verified release.
COMPILER_ENV = {"BLOOD_TOOLCHAIN": "local", "BLOOD_TOOLCHAIN_AUTO": "0"}
# The release digest covers the download. The tree digest verifies an existing
# installation, including the compiler, standard store, guides and packaged skill.
ARCHIVE = "634709a5df3dcea0b6922ad6d48c426cfe92987f1457c4a13e678ab4915cf1ab"
TREE = "7f835b89629f88281957b89227929aae0a21bc3889bbe2d71ac50354f9e7a999"


def pin():
    versions = re.findall(
        r'^\s*toolchain:\s*"(\d+\.\d+\.\d+)"\s*$', (ROOT / "workspace.blood").read_text(), re.M
    )
    if len(versions) != 1:
        raise ValueError("set a single exact toolchain version in workspace.blood")
    return versions[0]


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


def manifest(root):
    entries = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"unexpected symlink in {root}")
        name = path.relative_to(root).as_posix()
        if path.is_file() and name not in {".archive-sha256", ".source-repo"}:
            entries[name] = digest(path)
    return entries


def verify_release(root, version):
    if not root.is_dir():
        raise ValueError("run make setup-blood to install the workspace pin")
    tree = hashlib.sha256()
    for name, checksum in manifest(root).items():
        tree.update(name.encode() + b"\0" + checksum)
    if tree.hexdigest() != TREE:
        raise ValueError(
            f"unexpected Blood distribution contents at {root}. Verify the release before use"
        )
    if (root / "share/skill/.version").read_text().strip() != version:
        raise ValueError("the packaged Blood skill does not match the workspace pin")


def unpack(archive, target, version):
    if digest(archive).hex() != ARCHIVE:
        raise ValueError("Blood archive checksum mismatch. Discard the download")
    with tarfile.open(archive) as release:
        release.extractall(target, filter="data")
    verify_release(target, version)


def install(target, version):
    if target.exists() or target.is_symlink():
        verify_release(target, version)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/anomalyco/blood/releases/download/v{version}/blood-{version}-linux-x86_64.tar.gz"
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        archive = Path(temp) / "release.tar.gz"
        stage = Path(temp) / "toolchain"
        with urllib.request.urlopen(url, timeout=120) as source, archive.open("xb") as output:
            shutil.copyfileobj(source, output)
        unpack(archive, stage, version)
        (stage / ".archive-sha256").write_text(ARCHIVE + "\n")
        (stage / ".source-repo").write_text("anomalyco/blood\n")
        stage.rename(target)


def skill(root, destination, *, sync=False):
    source = root / "share/skill"
    if sync and not destination.exists():
        if any(
            path.is_symlink()
            for path in (destination, destination.parent, destination.parent.parent)
        ):
            raise ValueError("move aside the symlinked local skill path before syncing")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            stage = Path(temp) / "blood"
            shutil.copytree(source, stage)
            shutil.copyfile(root / "LICENSE", stage / "LICENSE")
            stage.rename(destination)
    if destination.exists() or destination.is_symlink():
        expected = manifest(source)
        expected["LICENSE"] = digest(root / "LICENSE")
        if destination.is_symlink() or manifest(destination) != expected:
            raise ValueError(
                "stale local Blood skill. Move it aside, then run make sync-blood-skill"
            )
        return destination
    return source


def run(command, *, cwd, env=None):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
    if result.returncode or result.stderr:
        raise ValueError(
            f"{command[0]} {command[1]} failed or emitted diagnostics\n{result.stderr or result.stdout}"
        )
    return result.stdout


def llvm():
    requested = os.environ.get("BLOOD_CC")
    candidates = [requested] if requested else ["clang-18", "clang-23", "clang"]
    for name in candidates:
        found = shutil.which(name)
        if not found:
            continue
        cc = Path(found).resolve()
        linker = cc.with_name("ld.lld")
        if not linker.is_file():
            continue
        clang = run([cc, "--version"], cwd=ROOT)
        ld = run([linker, "--version"], cwd=ROOT)
        version = re.search(r"\bclang version (\d+)\.(\d+)\.(\d+)", clang)
        if version:
            parts = tuple(map(int, version.groups()))
            if (
                parts[0] >= 16
                and not (23, 1, 0) <= parts <= (23, 1, 6)
                and f"LLD {parts[0]}." in ld
            ):
                print(
                    f"BLOOD_CC={cc} ({version[0]})\nLinker {linker} ({ld.splitlines()[0].split(' (')[0]})"
                )
                return cc
    raise ValueError(
        "set BLOOD_CC to a supported Clang with matching ld.lld, such as Clang 18 or 23.1.8"
    )


def counts(result, expected, *keys):
    return all(type(result.get(key)) is int and result[key] == expected for key in keys)


def verify_results(check, lint, tests, *, expected_tests=1):
    if check.get("ok") is not True or check.get("diagnostics") != []:
        raise ValueError("Blood check failed or produced diagnostics")
    if lint.get("findings") != [] or not counts(lint, 0, "count", "errors", "warnings", "advice"):
        raise ValueError("resolve all Blood lint findings, including advice")
    if (
        tests.get("ok") is not True
        or tests.get("target") != "x86_64-unknown-linux-gnu"
        or type(expected_tests) is not int
        or expected_tests < 1
        or not counts(tests, expected_tests, "picked", "executed", "passed")
        or not counts(tests, 0, "cached", "failed", "skipped", "refused", "omitted", "exit_code")
    ):
        raise ValueError("every Blood test must run exactly once without cached or skipped results")


def build_env(home, cc):
    return {
        **COMPILER_ENV,
        "HOME": str(home),
        "PATH": str(cc.parent) + os.pathsep + os.environ["PATH"],
        "BLOOD_CC": str(cc),
        "BLOOD_THREADS": "1",
        "BLOOD_NO_VERDICT_CACHE": "1",
    }


def smoke(exe, cc):
    with tempfile.TemporaryDirectory(prefix="blood-smoke-") as temp:
        work = Path(temp)
        project = work / "demo"
        binary = work / "app"
        env = build_env(temp, cc)
        run([exe, "new", "demo"], cwd=work, env=env)

        def blood(*args):
            return run([exe, *args], cwd=project, env=env)

        blood("pkg", "lock")
        lock = project / "package.lock"
        original = lock.read_bytes()
        blood("pkg", "fetch")
        blood("pkg", "fetch", "--offline")
        results = []
        for verb in ("check", "lint", "test"):
            result = json.loads(blood(verb, "--frozen", "--json"))
            if not isinstance(result, dict):
                raise ValueError(f"unexpected JSON from blood {verb}")
            results.append(result)
        verify_results(*results)
        blood("build", "--release", "--frozen", "-o", binary)
        result = subprocess.run(
            [binary], cwd=work, env=env, capture_output=True, timeout=10, check=True
        )
        if result.stdout != b"hello from demo\n" or result.stderr or lock.read_bytes() != original:
            raise ValueError("unexpected release output or modified lockfile")
        print(
            "Blood smoke passed. One test executed, lockfile unchanged, release output 'hello from demo'."
        )


@contextmanager
def locked_toolchain():
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise ValueError("this toolchain check requires Linux AMD64")
    version = pin()
    home = Path.home() / ".blood"
    root = home / "toolchains" / f"v{version}"
    home.mkdir(exist_ok=True)
    # Serialize across separate Make invocations and linked worktrees.
    with (home / "azure-iot-sdk-blood.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield root, version


def compiler(root, version):
    exe = root / "blood"
    found = run([exe, "--version"], cwd=ROOT, env={**COMPILER_ENV, "BLOOD_OFFLINE": "1"})
    if not found.startswith(f"blood {version} "):
        raise ValueError("compiler version differs from the workspace pin")
    print(f"{found.strip()} at {exe}")
    return exe, llvm()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("setup", "doctor", "sync", "smoke"))
    operation = parser.parse_args().operation
    with locked_toolchain() as (root, version):
        if operation == "setup":
            install(root, version)
            print(f"Verified Blood {version} at {root}")
            return
        verify_release(root, version)
        path = skill(root, LOCAL_SKILL, sync=operation == "sync")
        print(f"Official Blood skill {path / 'SKILL.md'}")
        if operation == "sync":
            return
        exe, cc = compiler(root, version)
        if operation == "smoke":
            smoke(exe, cc)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
        sys.exit(f"Blood toolchain check failed — {exc}")
