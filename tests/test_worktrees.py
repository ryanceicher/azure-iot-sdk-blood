"""Test the tracked T3 scripts without launching the desktop app."""

import json
import subprocess
import tempfile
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
        self.stage('file with "quotes" and spaces.txt', b"example\n")
        self.stage("tools/worktree_setup.py", (ROOT / "tools/worktree_setup.py").read_bytes())
        self.base = self.commit()
        self.git("update-ref", "refs/remotes/origin/main", self.base)

    def run_setup(self, *, allowed, cwd=None):
        cwd = cwd or self.root
        marker = cwd / "invoked"
        result = subprocess.run(
            ["sh", "-c", self.setup],
            cwd=cwd,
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

    def test_similarly_named_tag_cannot_supply_a_missing_remote_base(self):
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.git("tag", "refs/remotes/origin/main", self.base)
        self.run_setup(allowed=False)

    def test_hidden_makefile_changes_block_automatic_setup(self):
        recipe = self.root / "Makefile"
        original = recipe.read_bytes()
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                self.git("update-index", flag, "Makefile")
                recipe.write_text("setup-worktree:\n\t@echo changed > invoked\n")
                self.run_setup(allowed=False)
                self.git("update-index", "--no-" + flag[2:], "Makefile")
                # Git may skip restoring same-size edits with matching timestamps.
                recipe.write_bytes(original)
                self.git("add", "Makefile")
        self.run_setup(allowed=True)

    def test_ignore_stat_in_a_linked_worktree_cannot_hide_a_modified_recipe(self):
        self.git("config", "core.ignoreStat", "true")
        with tempfile.TemporaryDirectory() as tmp:
            linked = Path(tmp) / "linked"
            self.git("worktree", "add", "-q", "-b", "linked", str(linked), self.base)
            (linked / "Makefile").write_text("setup-worktree:\n\t@echo changed > invoked\n")
            self.run_setup(allowed=False, cwd=linked)

    def test_modified_guard_cannot_approve_itself(self):
        self.git("update-index", "--assume-unchanged", "tools/worktree_setup.py")
        (self.root / "tools/worktree_setup.py").write_text(
            "from pathlib import Path\nPath('invoked').touch()\n"
        )
        self.run_setup(allowed=False)

    def test_clean_filter_cannot_mask_different_local_bytes(self):
        attributes = self.root / ".git/info/attributes"
        attributes.write_text("Makefile text eol=crlf\n")
        recipe = self.root / "Makefile"
        original = recipe.read_bytes()
        recipe.write_bytes(original.replace(b"\n", b"\r\n"))
        # Refresh the stat cache for the normalized blob. Git reports clean,
        # leaving the raw content comparison as the only reason to refuse.
        self.git("add", "Makefile")
        status = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=self.root, env=self.env
        )
        self.assertEqual(status, b"")
        self.run_setup(allowed=False)
        attributes.unlink()
        recipe.write_bytes(original)
        self.git("add", "Makefile")
        self.run_setup(allowed=True)
