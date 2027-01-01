"""Rehearse an exact release candidate from three clean, external Blood projects."""

import argparse
import contextlib
import io
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path

import blood_toolchain as tool
import native
from check_adapter import PUBLIC_URL, digest, verify
from edge_peer import require

EXAMPLES = ("filter", "methods", "invoke")


def run(cwd, env, *cmd, timeout=120):
    # Never copy a subprocess's arguments, environment, diagnostics or paths
    # into the candidate record. Each failure is identified by the current step.
    return subprocess.run(
        cmd, cwd=cwd, env=env, check=True, text=True, capture_output=True, timeout=timeout
    ).stdout.strip()


def mirror_config(mirror, env):
    # Older versions of the native installer strip GIT_* variables when
    # exporting the build. Put protocol restrictions in the throwaway home.
    def git(*args):
        return run(mirror, env, "git", *args)

    require(git("rev-parse", "HEAD") == native.REVISION, "wrong native checkout")
    git("config", "--global", "protocol.allow", "never")
    git("config", "--global", "protocol.file.allow", "always")
    git("config", "--global", f"url.{mirror.as_uri()}.insteadOf", native.ORIGIN)
    entries = git("config", "--blob=HEAD:.gitmodules", "--get-regexp", r"^submodule\..+\.path$")
    for entry in entries.splitlines():
        key, relative = entry.split(" ", 1)
        origin = git("config", "--blob=HEAD:.gitmodules", key.removesuffix("path") + "url")
        checkout = mirror / relative
        expected = git("rev-parse", "HEAD:" + relative)
        require(git("-C", checkout, "rev-parse", "HEAD") == expected, "wrong submodule checkout")
        git("config", "--global", f"url.{checkout.as_uri()}.insteadOf", origin)


def checkout(work, env, rev, mirror):
    source = work / "source"
    if mirror:
        mirror_config(mirror, env)
    run(work, env, "git", "init", "-q", "-b", "candidate", source)
    url = tool.ROOT.as_uri() if mirror else PUBLIC_URL
    run(source, env, "git", "fetch", "--no-tags", url, rev)
    run(source, env, "git", "checkout", "-q", "-B", "candidate", "FETCH_HEAD")
    require(run(source, env, "git", "rev-parse", "HEAD") == rev, "wrong checkout")
    return source.as_uri() if mirror else PUBLIC_URL


def installed_path(work, env, rev, url, lock):
    prefix = work / "installed"
    check = [sys.executable, "-I", "-B", prefix / "check_adapter.py"]
    path = run(work, env, *check, "--rev", rev, "--url", url, "--lock", lock)
    require(Path(path) == prefix / "lib", "unexpected link directory")
    return path


def build(work, env, exe, rev, url, name, offline):
    project = work / ("rebuild" if offline else "initial") / name
    lock = project / "package.lock"
    if offline:
        project.mkdir(parents=True)
        for filename in ("package.blood", "package.lock", "main.blood"):
            shutil.copyfile(work / "initial" / name / filename, project / filename)
        before = digest(lock)
        run(project, env, exe, "pkg", "fetch", "--offline")
    else:
        project.parent.mkdir(exist_ok=True)
        run(project.parent, env, exe, "new", name)
        shutil.copyfile(work / "source/examples" / name / "main.blood", project / "main.blood")
        run(
            project,
            env,
            exe,
            "pkg",
            "add",
            url,
            "--rev",
            rev,
            "--path",
            "lib",
            "--name",
            "azure_iot",
            "--caps",
            "Env",
            "--allow-ffi",
        )
        run(project, env, exe, "pkg", "lock")
        before = digest(lock)
        run(project, env, exe, "pkg", "fetch")
    lib = installed_path(work, env, rev, url, lock)
    binary = project / "app"
    run(project, {**env, "LIBRARY_PATH": lib}, exe, "build", "--release", "--frozen", "-o", binary)
    require(digest(lock) == before, "lock changed")
    return {"lock_sha256": before, "binary_sha256": digest(binary)}


def rehearse(work, env, exe, rev, mirror, record):
    record["step"] = "fetch"
    url = checkout(work, env, rev, mirror)
    source = work / "source"
    record["step"] = "install"
    prefix = work / "installed"
    run(
        source,
        env,
        sys.executable,
        "-E",
        "-s",
        "-B",
        "tools/install_adapter.py",
        "--rev",
        rev,
        "--prefix",
        prefix,
        timeout=600,
    )
    info = verify(prefix, rev)
    require(
        info["blood"] == tool.pin() and info["native_build"] == native.STAMP.strip(),
        "unexpected compiler or native pin",
    )
    record["adapter"] = info
    record["step"] = "wrong-revision"
    wrong = ("0" if rev[0] != "0" else "1") + rev[1:]
    refusal = subprocess.run(
        [sys.executable, "-I", "-B", prefix / "check_adapter.py", "--rev", wrong],
        cwd=work,
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
    )
    require(
        refusal.returncode == 1 and "adapter revision mismatch" in refusal.stderr,
        "wrong revision was not rejected",
    )
    record["mismatch"] = "rejected"
    builds = record["initial"] = {}
    for name in EXAMPLES:
        record["step"] = "build-" + name
        builds[name] = build(work, env, exe, rev, url, name, False)
    shutil.rmtree(source)
    record["step"] = "offline-and-peers"
    result = run(
        work,
        {**env, "BLOOD_OFFLINE": "1", "GIT_ALLOW_PROTOCOL": "file"},
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        sys.executable,
        "-E",
        "-s",
        "-B",
        tool.ROOT / "tools/candidate_offline.py",
        exe,
        rev,
        url,
        timeout=300,
    )
    record.update(json.loads(result))
    require(record["step"] == "peers-complete", "offline checks failed")
    record["step"] = "compare"
    compare(builds, record["offline"])
    record["step"] = "complete"
    record["status"] = "passed"


def compare(initial, offline):
    for name in EXAMPLES:
        for key in ("lock_sha256", "binary_sha256"):
            require(initial[name][key] == offline[name][key], f"{name} {key} changed")


def check(args, record):
    require(re.fullmatch("[0-9a-f]{40}", args.rev), "invalid commit")
    if args.local:
        require([name for _, name in socket.if_nameindex()] == ["lo"], "isolate local rehearsal")
    require(
        run(tool.ROOT, os.environ, "git", "rev-parse", "HEAD") == args.rev,
        "run the checked-out candidate",
    )
    require(not run(tool.ROOT, os.environ, "git", "status", "--porcelain"), "dirty checkout")
    record.update(
        candidate=args.rev,
        source="exact-local-tree" if args.local else PUBLIC_URL,
        package_path="lib",
        python=platform.python_version(),
        openssl=ssl.OPENSSL_VERSION,
    )
    with tool.locked_toolchain() as (root, version), tempfile.TemporaryDirectory() as temp:
        tool.verify_release(root, version)
        with contextlib.redirect_stdout(io.StringIO()):
            exe, cc = tool.compiler(root, version)
        work = Path(temp)
        (work / "home").mkdir()
        env = {
            **tool.build_env(work / "home", cc),
            "BLOOD_PKG_CACHE": str(work / "cache"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file" if args.local else "https",
            "GIT_TERMINAL_PROMPT": "0",
        }
        record["blood"] = run(work, env, exe, "--version")
        for name, command in (("clang", cc), ("lld", cc.with_name("ld.lld")), ("git", "git")):
            text = run(work, env, command, "--version")
            match = re.search(r"\d+\.\d+\.\d+", text)
            require(match, "unexpected tool version")
            record[name] = match[0]
        rehearse(work, env, exe, args.rev, args.local, record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rev", required=True)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--public", action="store_true", help="fetch the public GitHub URL")
    choice.add_argument(
        "--local",
        type=Path,
        metavar="AZURE_SDK_C",
        help="pinned checkout with top-level submodules",
    )
    args = parser.parse_args()
    if args.local:
        args.local = args.local.resolve()
    record = {"status": "failed", "step": "candidate"}
    try:
        check(args, record)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return 1
    finally:
        print(json.dumps(record, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
