"""Exercise locally built Linux AMD64 module and peer images with rootless Podman."""

import argparse
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

USERNS = "--userns=keep-id:uid=10001,gid=10001"


def podman(*args, check=True):
    return subprocess.run(
        ["podman", *args], text=True, capture_output=True, timeout=50, check=check
    )


def inspect(image):
    value = json.loads(podman("image", "inspect", image).stdout)[0]
    if (value["Os"], value["Architecture"], value["Config"]["User"]) != (
        "linux",
        "amd64",
        "10001:10001",
    ):
        raise ValueError("expected a non-root Linux AMD64 image")
    return {"id": value["Id"], "digest": value["Digest"]}


def exercise(module, peer, case):
    name = "blood-peer-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as directory:
        shared = Path(directory)
        try:
            podman(
                "run",
                "--pull=never",
                "--name",
                name,
                "-d",
                "--network=none",
                USERNS,
                "--sysctl=net.ipv4.ip_unprivileged_port_start=0",
                "-v",
                f"{shared}:/shared:z",
                peer,
                case,
            )
            settings = shared / "module.env"
            for _ in range(200):
                if settings.exists():
                    break
                time.sleep(0.05)
            else:
                raise ValueError(f"{case} peer failed to start")
            invoke = case == "invoke"
            command = ["--entrypoint=/opt/module/invoke"] if invoke else []
            arguments = ["device", "leaf", "probe", "{}"] if invoke else []
            child = podman(
                "run",
                "--pull=never",
                "--rm",
                "--name",
                name + "-app",
                "--network=container:" + name,
                USERNS,
                "--read-only",
                "--cap-drop=all",
                "--env-file",
                settings,
                "-v",
                f"{shared}:/shared:ro,z",
                *command,
                module,
                *arguments,
            )
            expected = "Method returned 200 null" if invoke else "Peer acknowledged output1"
            if child.stdout or child.stderr.strip() != expected:
                raise ValueError(f"unexpected {case} example output")
            (shared / "finished").touch()
            if podman("wait", name).stdout.strip() != "0":
                raise ValueError(f"{case} peer failed")
            return json.loads(podman("logs", name).stdout)
        finally:
            podman("rm", "--force", "--ignore", name + "-app", name, check=False)


def dependencies(module):
    # Damage only this disposable container's writable layer. The exact same
    # image must subsequently start with its default unprivileged user.
    failure = podman(
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--user=0",
        "--entrypoint=/bin/sh",
        module,
        "-ec",
        "rm /usr/lib/x86_64-linux-gnu/libcurl.so.4; exec /opt/module/filter",
        check=False,
    )
    if failure.returncode != 127 or "libcurl.so.4: cannot open shared object" not in failure.stderr:
        raise ValueError("missing libcurl did not produce the expected loader failure")
    output = podman(
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--entrypoint=/bin/sh",
        module,
        "-ec",
        """
        test "$(id -u)" = 10001
        for exe in blood cc clang; do if command -v "$exe"; then exit 1; fi; done
        for exe in /opt/module/*; do ldd "$exe"; done
        """,
    ).stdout
    if "not found" in output:
        raise ValueError("unresolved runtime library")
    return sorted({row.split()[0] for row in output.splitlines() if "=>" in row})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module")
    parser.add_argument("peer")
    args = parser.parse_args()
    module, peer = inspect(args.module), inspect(args.peer)
    libs = dependencies(module["id"])
    cases = [exercise(module["id"], peer["id"], case) for case in ("forward", "invoke")]
    print(json.dumps({"module": module, "peer": peer, "libraries": libs, "cases": cases}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Image check failed — {exc}")
