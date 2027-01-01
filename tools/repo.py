"""Validate the staged tree without consulting unstaged files or global ignores."""

import subprocess
import sys
import tempfile
from pathlib import Path

MAX_BYTES = 1024 * 1024


def git(*args: str, env=None) -> bytes:
    return subprocess.check_output(["git", *args], env=env)


def text_problem(data: bytes) -> str | None:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "save as UTF-8 or move binary output to dist/"
    if b"\0" in data:
        return "remove NUL bytes or move binary output to dist/"
    if b"\r" in data:
        return "use LF line endings"
    if data and not data.endswith(b"\n"):
        return "add a final newline"
    if b" \n" in data or b"\t\n" in data:
        return "remove trailing whitespace"
    return None


def staged_paths() -> set[bytes]:
    # ls-files also reports intent-to-add placeholders as empty files. Ask Git
    # which paths would actually be committed, without writing trees or an index.
    empty = git("hash-object", "-t", "tree", "/dev/null").decode().strip()
    paths = git(
        "diff",
        "--cached",
        "--ita-invisible-in-index",
        "--ignore-submodules=none",
        "--no-renames",
        "--no-ext-diff",
        "--name-only",
        "-z",
        empty,
        "--",
    )
    return set(paths.split(b"\0")[:-1])


def index_entries(env=None):
    fields = "--format=%(objectmode) %(objectname) %(objectsize) %(stage)%x09%(path)"
    for record in git("ls-files", "-z", fields, env=env).split(b"\0")[:-1]:
        metadata, path = record.split(b"\t", 1)
        mode, oid, size, stage = metadata.decode("ascii").split()
        yield path, mode, oid, size, stage


def check_index() -> int:
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("run from the repository root")
    paths = staged_paths()
    errors = []
    rules = None
    for raw_path, mode, oid, size, stage in index_entries():
        path = raw_path.decode("utf-8", errors="surrogateescape")
        if stage != "0":
            problem = "resolve the merge conflict and stage the result"
        elif raw_path not in paths:
            continue
        elif mode not in ("100644", "100755"):
            problem = "stage regular source files only"
        elif int(size) > MAX_BYTES:
            problem = "split sources over 1 MiB or move generated output to dist/"
        elif (
            not path.isprintable()
            or "\\" in path
            or any(part != part.strip() for part in path.split("/"))
        ):
            problem = "use a printable UTF-8 path without backslashes or outer whitespace"
        elif path.endswith("/.gitignore"):
            problem = "keep ignore rules in the root .gitignore"
        else:
            data = git("cat-file", "blob", oid)
            problem = text_problem(data)
            if path == ".gitignore" and not problem:
                rules = data
        if problem:
            errors.append(f"{path!a} — {problem}")

    # --exclude-standard would use the working tree and each developer's personal rules.
    if rules is None:
        errors.append("stage a valid root .gitignore")
    else:
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / "rules"
            staged.write_bytes(rules)
            # Directory-only rules must not see unstaged directories.
            ignored = git(
                f"--work-tree={directory}", "ls-files", "-zci", f"--exclude-from={staged}"
            )
        for raw_path in sorted(paths.intersection(ignored.split(b"\0"))):
            path = raw_path.decode("utf-8", errors="surrogateescape")
            errors.append(f"{path!a} — ignored by .gitignore, unstage it and keep it local")
    if errors:
        raise ValueError("\n".join(errors))
    return len(paths)


if __name__ == "__main__":
    try:
        print(f"Checked {check_index()} paths in the Git index.")
    except (ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Repository check failed\n{exc}")
