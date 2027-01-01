"""Test the tracked T3 scripts without launching the desktop app."""

import json
import subprocess
from pathlib import Path

from git_fixture import GitFixture

ROOT = Path(__file__).resolve().parents[1]


class WorktreeTests(GitFixture):
    def setUp(self):
        super().setUp()
        config = json.loads((ROOT / "t3.json").read_text())
        self.assertEqual(config["defaultThreadEnvMode"], "worktree")
        scripts = config["scripts"]
        automatic = [s for s in scripts if s.get("runOnWorktreeCreate")]
        self.assertEqual(len(automatic), 1)
        self.assertIs(automatic[0]["async"], False)
        self.setup = automatic[0]["command"]
        commands = {s["name"]: s["command"] for s in scripts}
        self.assertEqual(commands["Check"], "make check")
        self.assertEqual(commands["Doctor"], "make doctor")
        self.stage("Makefile", b"setup-worktree:\n\t@echo trusted > invoked\n")
        self.base = self.commit()
        self.git("update-ref", "refs/remotes/origin/main", self.base)

    def run_setup(self, *, allowed):
        marker = self.root / "invoked"
        result = subprocess.run(
            ["sh", "-c", self.setup],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0 if allowed else 1, result)
        self.assertEqual(marker.exists(), allowed)
        if not allowed:
            self.assertIn("Skipped automatic setup", result.stderr)

    def test_clean_topic_at_tracked_base(self):
        self.run_setup(allowed=True)

    def test_no_checkout_code_runs_for_changed_or_unknown_source(self):
        self.git("config", "status.showUntrackedFiles", "no")
        (self.root / "local.mk").touch()
        self.run_setup(allowed=False)
        (self.root / "local.mk").unlink()
        self.stage("new.txt", b"changed\n")
        self.run_setup(allowed=False)
        self.commit()
        self.run_setup(allowed=False)
        self.git("switch", "-q", "--detach", self.base)
        self.run_setup(allowed=False)
        self.git("switch", "-qc", "main")
        self.run_setup(allowed=False)
        self.git("switch", "-qc", "another")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.run_setup(allowed=False)

    def test_ambiguous_short_branch_name_still_blocks_main(self):
        self.git("tag", "main")
        self.git("branch", "-m", "main")
        self.run_setup(allowed=False)

    def test_ignored_file_cannot_replace_the_tracked_setup(self):
        (self.root / ".git/info/exclude").write_text("GNUmakefile\n")
        (self.root / "GNUmakefile").write_text("setup-worktree:\n\t@echo unexpected > invoked\n")
        self.run_setup(allowed=False)
