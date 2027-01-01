"""Validate the staged tree without consulting unstaged files or global ignores."""

import subprocess
import sys
import tempfile
from pathlib import Path

MAX_BYTES = 1024 * 1024


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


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


def check_index() -> int:
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("run from the repository root")
    fields = "--format=%(objectmode) %(objectname) %(objectsize) %(stage)%x09%(path)"
    records = git("ls-files", "-z", fields).split(b"\0")[:-1]
    errors = []
    rules = None
    for record in records:
        metadata, raw_path = record.split(b"\t", 1)
        mode, oid, size, stage = metadata.decode("ascii").split()
        path = raw_path.decode("utf-8", errors="surrogateescape")
        if stage != "0":
            problem = "resolve the merge conflict and stage the result"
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
            ignored = git("ls-files", "-zci", f"--exclude-from={staged}")
        for raw_path in ignored.split(b"\0")[:-1]:
            path = raw_path.decode("utf-8", errors="surrogateescape")
            errors.append(f"{path!a} — ignored by .gitignore, unstage it and keep it local")
    if errors:
        raise ValueError("\n".join(errors))
    return len(records)


if __name__ == "__main__":
    try:
        print(f"Checked {check_index()} paths in the Git index.")
    except (ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Repository check failed\n{exc}")
