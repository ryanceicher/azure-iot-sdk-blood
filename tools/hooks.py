"""Install the clone's Git hooks, or check the ref updates Git sends to pre-push."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from publication import BINARY, BINARY_SHA256, verify
from repo import git

ROOT = Path(__file__).resolve().parents[1]
COMMIT = b"""#!/bin/sh
# Managed by make install-hooks
if test "$(git symbolic-ref -q HEAD)" = refs/heads/main; then
    echo 'No commits on main. Create a topic branch and open a pull request.' >&2
    exit 1
fi
exec make --no-print-directory repo-check
"""
PUSH = b"""#!/bin/sh
# Managed by make install-hooks
exec python3 -E -s -B -W error tools/hooks.py push
"""
HOOKS = {"pre-commit": COMMIT, "pre-merge-commit": COMMIT, "pre-push": PUSH}


def install():
    if not ROOT.samefile(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))):
        raise ValueError("run make install-hooks from a trusted project checkout")
    custom = subprocess.run(["git", "config", "--get", "core.hooksPath"], stdout=subprocess.DEVNULL)
    if custom.returncode != 1:
        raise ValueError("keep your custom core.hooksPath and integrate the checks manually")
    verify(BINARY, BINARY_SHA256)
    folder = Path(os.fsdecode(git("rev-parse", "--git-path", "hooks").rstrip(b"\n")))
    if folder.is_symlink():
        raise ValueError("refusing to install into a symlinked hooks directory")
    folder.mkdir(parents=True, exist_ok=True)
    # Preflight every name before writing any hook. Linked worktrees share this directory.
    for name, content in HOOKS.items():
        path = folder / name
        if path.is_symlink() or (
            path.exists()
            and (not path.is_file() or path.stat().st_nlink != 1 or path.read_bytes() != content)
        ):
            raise ValueError(f"keep your existing {name} hook and integrate the checks manually")
    for name, content in HOOKS.items():
        path = folder / name
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(content)
        path.chmod(0o755)
        print(f"Enabled {name} in {folder}")


def push(lines):
    tips, bases = set(), set()
    for line in lines:
        fields = line.rstrip(b"\n").rsplit(b" ", 3)
        if len(fields) != 4:
            raise ValueError("invalid Git pre-push update")
        _, tip, destination, base = fields
        if destination == b"refs/heads/main":
            raise ValueError(
                "no direct updates to main. Push a topic branch and open a pull request"
            )
        if not all(re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", oid) for oid in (tip, base)):
            raise ValueError("invalid Git pre-push object IDs")
        if int(tip, 16) == 0:
            continue
        tips.add(tip.decode())
        if int(base, 16):
            bases.add(base.decode())
    if not tips:
        return
    # Only the receiver's advertised IDs describe what it already has. A new
    # branch or a repointed remote may have no common published history.
    command = [sys.executable, "-E", "-s", "-B", "-W", "error", "tools/publication.py", "history"]
    for tip in sorted(tips):
        command.extend(["--tip", tip])
    for base in sorted(bases):
        command.extend(["--base", base])
    subprocess.run(command, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("install", "push"))
    args = parser.parse_args()
    try:
        if args.operation == "install":
            install()
        else:
            push(sys.stdin.buffer)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Git hook failed — {exc}")
