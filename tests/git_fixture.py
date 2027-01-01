"""Git fixtures independent of the invoking user's checkout and hooks."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class GitFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # A hook or linked worktree must never redirect fixture Git to the parent index.
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "fixture")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.stage(".gitignore", b"/dist/\n.env\n")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)

    def stage(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.git("add", "-f", "--", name)

    def commit(self, message="fixture"):
        self.git("commit", "-qm", message)
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.root, env=self.env, text=True
        ).strip()
