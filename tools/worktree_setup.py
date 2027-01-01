"""Run from the trusted origin/main blob before executing any files in a new checkout."""

import os
import stat
import subprocess
import sys


def git(*args, data=None):
    return subprocess.check_output(["git", "--no-replace-objects", *args], input=data)


def fresh_topic(base):
    branch = git("symbolic-ref", "-q", "HEAD").rstrip(b"\n")
    if not branch.startswith(b"refs/heads/") or branch == b"refs/heads/main":
        return False
    if git("show-ref", "--verify", "--hash", "--", branch).strip() != base.encode():
        return False
    if git("rev-parse", "--show-prefix").strip() or git("status", "--porcelain", "-uno"):
        return False

    # With no exclusion rules, --others includes ignored files. Only ordinary
    # tracked files get H. Sparse and assume-unchanged entries must stop setup.
    entries = git("ls-files", "-v", "-z", "--cached", "--others").split(b"\0")[:-1]
    for entry in entries:
        if not entry.startswith(b"H ") or not stat.S_ISREG(os.lstat(entry[2:]).st_mode):
            return False

    # Status can trust cached timestamps or clean filters. Compare unfiltered
    # bytes with the exact tree before allowing the local Makefile to run.
    paths = git("ls-tree", "-r", "--name-only", base)
    if paths != git("ls-files"):
        return False
    actual = git("hash-object", "--no-filters", "--stdin-paths", data=paths)
    return actual == git("ls-tree", "-r", "--format=%(objectname)", base)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 2 and fresh_topic(sys.argv[1]):
            os.execvp("make", ["make", "-f", "Makefile", "setup-worktree"])
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Worktree check failed — {exc}", file=sys.stderr)
    sys.exit("Skipped automatic setup. Review the checkout and run make setup-worktree if trusted.")
