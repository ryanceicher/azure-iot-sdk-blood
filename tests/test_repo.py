"""Exercise the public checker against disposable Git indexes."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[1] / "tools" / "repo.py"


class IndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # A hook or linked worktree must never redirect fixture Git to the parent index.
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.stage(".gitignore", b"/dist/\n.env\n")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)

    def stage(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.git("add", "-f", "--", name)

    def check(self, problem=None, *, cwd=None):
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-W", "error", CHECKER],
            cwd=cwd or self.root,
            env=self.env,
            capture_output=True,
            text=True,
        )
        if problem:
            self.assertEqual(result.returncode, 1, result)
            self.assertIn(problem, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result)
            self.assertIn("paths in the Git index", result.stdout)

    def test_forced_output_and_unstaged_rule_changes(self):
        self.stage("dist/report.txt", b"test output\n")
        (self.root / ".gitignore").write_bytes(b"")
        self.check("'dist/report.txt' — ignored by .gitignore")
        self.git("rm", "--cached", "-q", "dist/report.txt")
        self.check()

    def test_personal_exclusions_and_unstaged_files_are_irrelevant(self):
        (self.root / ".git/info/exclude").write_bytes(b"*.md\n")
        self.stage("docs/quick start.md", "Café\n".encode())
        (self.root / "docs/quick start.md").write_bytes(b"\0")
        (self.root / ".gitignore").write_bytes(b"*.md\n")
        self.check()

    def test_staged_text_and_size(self):
        for data, message in (
            (b"\xff\n", "UTF-8"),
            (b"\0\n", "NUL"),
            (b"text\r\n", "LF line endings"),
            (b"text", "final newline"),
            (b"x \n", "trailing whitespace"),
            (b"x\t\ny\n", "trailing whitespace"),
            (b"x" * (1024 * 1024) + b"\n", "over 1 MiB"),
        ):
            with self.subTest(message=message):
                self.stage("example.txt", data)
                (self.root / "example.txt").write_bytes(b"fixed\n")
                self.check(message)
                self.git("add", "example.txt")
                self.check()

    def test_unsafe_paths(self):
        for name in ("a\nb", "a\\b", "docs/ draft", "dir /file", "bad\udcff"):
            with self.subTest(name=name):
                self.stage(name, b"test\n")
                self.check("printable UTF-8 path")
                self.git("rm", "-qf", "--", name)
                self.check()

    def test_symlink(self):
        (self.root / "alias").symlink_to(".gitignore")
        self.git("add", "alias")
        self.check("regular source files")
        self.git("rm", "-qf", "alias")
        self.check()

    def test_root_rules_required(self):
        self.git("rm", "-qf", ".gitignore")
        self.check("stage a valid root .gitignore")
        self.stage("sub/.gitignore", b"*.txt\n")
        self.check("keep ignore rules in the root")
        self.git("mv", "sub/.gitignore", ".gitignore")
        self.check()

    def test_subdirectory_cannot_hide_other_entries(self):
        sub = self.root / "docs"
        sub.mkdir()
        self.check("repository root", cwd=sub)
        self.check()

    def test_unmerged_index(self):
        oid = subprocess.check_output(
            ["git", "rev-parse", ":.gitignore"], cwd=self.root, env=self.env
        ).strip()
        subprocess.run(
            ["git", "update-index", "--index-info"],
            input=b"100644 " + oid + b" 2\tconflict.txt\n",
            cwd=self.root,
            env=self.env,
            check=True,
        )
        self.check("resolve the merge conflict")
        self.stage("conflict.txt", b"resolved\n")
        self.check()

    def test_intent_to_add_cannot_restore_deleted_rules(self):
        self.git(
            "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base"
        )
        self.stage("dist/report.txt", b"generated\n")
        self.git("rm", "-q", "--cached", ".gitignore")
        self.git("add", "-N", ".gitignore")
        self.check("stage a valid root .gitignore")
        self.git("add", ".gitignore")
        self.check("ignored by .gitignore")
        self.git("rm", "-q", "--cached", "dist/report.txt")
        self.check()

    def test_intent_to_add_skipped_but_real_empty_file_checked(self):
        self.stage(".gitignore", b"/dist/\n.env\n")
        (self.root / ".env").touch()
        self.git("add", "-Nf", ".env")
        self.check()
        self.git("add", "-f", ".env")
        self.check("ignored by .gitignore")
        self.git("rm", "-q", "--cached", ".env")
        self.check()

    def test_unstaged_directory_cannot_change_staged_regular_file(self):
        self.stage("dist", b"regular file\n")
        self.check()
        (self.root / "dist").unlink()
        (self.root / "dist").mkdir()
        self.check()
