"""Build the SDK and prove a fresh, separately resolved Blood consumer can use it."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import blood_toolchain as tool
import compatibility
import native
from edge_peer import require
from verify_edge import SCENARIOS, verify

ROOT = tool.ROOT
DIST = ROOT / "dist"


def app(name):
    return tool.executable(DIST / name)


def workspace(exe, env):
    def blood(*args):
        return tool.run([exe, *args], cwd=ROOT, env=env)

    lock = ROOT / "package.lock"
    original = lock.read_bytes()
    blood("pkg", "fetch", "--offline")
    check = json.loads(blood("check", "--frozen", "--json"))
    lint = json.loads(blood("lint", "--frozen", "--json"))
    tests = json.loads(blood("test", "--release", "--frozen", "--json"))
    tool.verify_results(check, lint, tests, expected_tests=tests.get("picked"))
    print(f"Blood check and lint clean, {tests['passed']} release tests passed")
    mapped = json.loads(blood("map", "--sig", "--json", "azure_iot.*"))
    public = sorted(s["sig"] for s in mapped["sigs"] if s["visibility"] == "pub")
    listing = "\n".join(public) + "\n"
    (DIST / "azure_iot.sig").write_text(listing)
    guide = (ROOT / "docs/client.md").read_text(encoding="utf-8")
    require(
        public and "```text\n" + listing + "```" in guide,
        "review dist/azure_iot.sig and update docs/client.md",
    )
    for name in ("filter", "exercise", "methods", "invoke", "worker"):
        blood("build", name + ".main", "--release", "--frozen", "-o", app(name))
    require(lock.read_bytes() == original, "workspace lockfile changed")


def fixture(work, env):
    # Resolve the current sources, including edits before commit, via a real
    # Git dependency outside the workspace. Never commit in the user's clone.
    repo = work / "source"
    (repo / "lib/native").mkdir(parents=True)
    for path in [
        *(ROOT / "lib").glob("*.blood"),
        *(ROOT / "lib/native").glob("*.[ch]"),
        ROOT / "LICENSE",
    ]:
        shutil.copyfile(path, repo / path.relative_to(ROOT))

    def git(*args):
        return tool.run(["git", *args], cwd=repo, env=env).strip()

    git("init", "-q", "-b", "fixture")
    git("add", "lib", "LICENSE")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-q",
        "-m",
        "Package fixture",
    )
    return repo, git("rev-parse", "HEAD")


def ownership_checks(exe, project, env):
    # Compile from outside the library. A diagnostic unrelated to ownership
    # (such as a missing package) cannot satisfy one of these negative cases.
    path = project / "invalid.blood"
    close = "azure_iot.close_quiet(move client)"
    for rule, body in {
        "sealed_field_read": "let _ = client.handle\n    " + close,
        "not_copyable": "let _ = client.clone()\n    " + close,
        "use_after_move": close + "\n    let _ = client.pending()",
        "linear_not_consumed": "let _ = client.pending()",
    }.items():
        path.write_text(
            "namespace filter\n\n"
            "priv fn misuse(move client: azure_iot.ModuleClient) needs { azure_iot.Edge } {\n"
            f"    {body}\n"
            "}\n"
        )
        result = subprocess.run(
            [exe, "check", "--frozen", "--json"],
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        require(
            result.returncode == 1
            and any(
                f"rejected {rule}:" in item for item in json.loads(result.stdout)["diagnostics"]
            ),
            f"expected the consumer to fail with {rule}",
        )
    path.unlink()


def local_git_url(repo):
    # Blood 0.0.30 refuses percent escapes in file URLs. A Windows user
    # profile (and thus TEMP) can contain spaces even in a short checkout.
    url = repo.as_uri()
    if tool.WINDOWS and "%" in url:
        import ctypes

        short = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetShortPathNameW(str(repo), short, len(short))
        if 0 < size < len(short) and repo.samefile(short.value):
            url = Path(short.value).as_uri()
        require(
            "%" not in url,
            "use a private TMP and TEMP directory with a simple ASCII path without spaces",
        )
    return url


def downstream(exe, work, env):
    repo, revision = fixture(work, env)
    tool.run([exe, "new", "filter"], cwd=work, env=env)
    project = work / "filter"
    shutil.copyfile(ROOT / "examples/filter/main.blood", project / "main.blood")
    add = [
        exe,
        "pkg",
        "add",
        local_git_url(repo),
        "--rev",
        revision,
        "--path",
        "lib",
        "--name",
        "azure_iot",
    ]
    manifest = project / "package.blood"
    original = manifest.read_bytes()
    for flags, missing in [
        (["--allow-ffi"], "caps: [.Env]"),
        (["--caps", "Env"], "allow_ffi: true"),
    ]:
        result = subprocess.run(
            [*add, *flags], cwd=project, env=env, text=True, capture_output=True, timeout=30
        )
        require(
            result.returncode == 3 and "requires " + missing in result.stdout + result.stderr,
            f"expected the consumer to reject a dependency for missing {missing}",
        )
        require(manifest.read_bytes() == original, "refused dependency changed package.blood")
    tool.run([*add, "--caps", "Env", "--allow-ffi"], cwd=project, env=env)

    def blood(*args):
        return tool.run([exe, *args], cwd=project, env=env)

    blood("pkg", "lock")
    blood("pkg", "fetch")
    lock = project / "package.lock"
    original = lock.read_bytes()
    require(revision.encode() in original, "consumer did not resolve the intended revision")
    repo.rename(work / "unavailable")
    blood("pkg", "fetch", "--offline")
    ownership_checks(exe, project, env)
    blood("check", "--frozen")
    blood("lint", "--frozen")
    blood("build", "--release", "--frozen", "-o", app("consumer"))
    require(lock.read_bytes() == original, "consumer lockfile changed")
    # Verify the full invocation example with only the fetched interface
    # and the same offline lock, outside the SDK's own workspace.
    source = (ROOT / "examples/invoke/main.blood").read_text()
    (project / "main.blood").write_text(source.replace("namespace invoke", "namespace filter", 1))
    blood("build", "--release", "--frozen", "-o", app("consumer-invoke"))
    require(lock.read_bytes() == original, "invocation consumer lockfile changed")
    print("Separate Git consumer verified grants and ownership, then built both examples offline")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    native.verify()
    native.check_queue()
    with tool.locked_toolchain() as (root, version), tool.build_directory() as temp:
        tool.verify_release(root, version)
        exe, cc = tool.compiler(root, version)
        env = {
            **tool.build_env(temp, cc),
            "BLOOD_PKG_CACHE": str(temp / "packages"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
        }
        lib = str(native.PREFIX / "lib")
        if tool.WINDOWS:
            env["LIB"] = lib + os.pathsep + env["LIB"]
        else:
            env["LIBRARY_PATH"] = lib
        workspace(exe, env)
        if args.build_only:
            return
        downstream(exe, temp, env)
        subprocess.run(
            [sys.executable, "-E", "-s", "-B", "-W", "error", ROOT / "tools/check_diagnostics.py"],
            cwd=ROOT,
            check=True,
            timeout=75,
        )
        results = verify(
            {
                "filter": app("consumer"),
                "exercise": app("exercise"),
                "methods": app("methods"),
                "worker": app("worker"),
            },
            SCENARIOS,
        )
        count = compatibility.validate(compatibility.DOCUMENT.read_text(encoding="utf-8"), results)
        print(f"Validated {count} compatibility scenarios against this run")
        subprocess.run(
            [sys.executable, "-E", "-s", "-B", "-W", "error", ROOT / "tools/check_stalls.py"],
            cwd=ROOT,
            check=True,
            timeout=105,
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, EOFError, subprocess.SubprocessError) as exc:
        sys.exit(f"SDK check failed — {exc}")
