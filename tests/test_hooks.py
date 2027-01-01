"""Exercise actual commits, merges and pushes against disposable local remotes."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from git_fixture import GitFixture

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ("pre-commit", "pre-merge-commit", "pre-push")


class HookTests(GitFixture):
    def setUp(self):
        super().setUp()
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.other = Path(temp.name)
        self.hooks = self.root / ".git/hooks"
        self.hooks.mkdir(exist_ok=True)
        for name in (
            ".gitignore",
            "Makefile",
            "tools/repo.py",
            "tools/publication.py",
            "tools/gitleaks.toml",
            "tools/hooks.py",
        ):
            self.stage(name, (ROOT / name).read_bytes())
        self.base = self.commit()
        self.git("branch", "main")
        self.provision(self.root)

    def provision(self, root):
        scanner = Path(".venv/tools/bin/gitleaks")
        (root / scanner.parent).mkdir(parents=True)
        (root / scanner).symlink_to(ROOT / scanner)

    def run_tool(self, *args, cwd=None, error=None):
        result = subprocess.run(
            args, cwd=cwd or self.root, env=self.env, capture_output=True, text=True, timeout=30
        )
        if error:
            self.assertNotEqual(result.returncode, 0, result)
            self.assertIn(error, result.stderr + result.stdout)
        else:
            self.assertEqual(result.returncode, 0, result)
        return result.stdout.strip()

    def install(self, **kwargs):
        self.run_tool("make", "install-hooks", **kwargs)

    def remote(self):
        remote = self.other / "remote.git"
        self.git("clone", "-q", "--bare", "--no-local", ".", str(remote))
        self.git("remote", "add", "origin", str(remote))
        return remote

    def test_existing_custom_hook_preserved_without_partial_installation(self):
        custom = self.hooks / "pre-push"
        custom.write_bytes(b"custom hook\n")
        self.install(error="existing pre-push")
        self.assertEqual(custom.read_bytes(), b"custom hook\n")
        self.assertFalse((self.hooks / "pre-commit").exists())
        custom.unlink()
        self.git("config", "core.hooksPath", "custom-hooks")
        self.install(error="core.hooksPath")
        self.assertFalse((self.root / "custom-hooks").exists())

    def test_linked_hooks_and_directory_are_never_overwritten(self):
        victim = self.other / "file"
        victim.write_bytes(b"keep me\n")
        custom = self.hooks / "pre-merge-commit"
        custom.symlink_to(victim)
        self.install(error="existing pre-merge-commit")
        custom.unlink()
        os.link(victim, custom)
        self.install(error="existing pre-merge-commit")
        self.assertEqual(victim.read_bytes(), b"keep me\n")
        self.assertFalse((self.hooks / "pre-commit").exists())
        shutil.rmtree(self.hooks)
        self.hooks.symlink_to(self.other, target_is_directory=True)
        self.install(error="symlinked hooks directory")
        self.assertFalse((self.other / "pre-commit").exists())

    def test_linked_worktree_install_and_repeat(self):
        linked = self.other / "linked"
        self.git("worktree", "add", "-q", "-b", "topic", str(linked))
        self.provision(linked)
        self.install(cwd=linked)
        state = {name: (self.hooks / name).read_bytes() for name in HOOKS}
        self.install()
        for name in HOOKS:
            self.assertTrue(os.access(self.hooks / name, os.X_OK))
            self.assertEqual((self.hooks / name).read_bytes(), state[name])
        self.run_tool("git", "commit", "--allow-empty", "-qm", "linked", cwd=linked)
        self.git("switch", "-q", "main")
        self.run_tool(
            "git", "commit", "--allow-empty", "-qm", "blocked", error="No commits on main"
        )
        self.assertEqual(self.run_tool("git", "rev-parse", "HEAD"), self.base)

    def test_real_commit_checks_index_not_unstaged_replacements(self):
        self.install()
        self.stage("note.md", b"missing newline")
        (self.root / "note.md").write_bytes(b"correct\n")
        self.run_tool("git", "commit", "-qm", "bad", error="final newline")
        self.git("add", "note.md")
        (self.root / "note.md").write_bytes(b"unstaged")
        self.commit()
        self.assertEqual(self.run_tool("git", "show", "HEAD:note.md"), "correct")
        self.stage("local.txt", b"-----BEGIN " + b"PRIVATE KEY-----\n")
        self.run_tool("git", "commit", "-qm", "bad", error="possible secret")

    def test_merge_commit_rejected_on_main_but_allowed_on_topic(self):
        self.stage("change.md", b"updated\n")
        self.commit()
        self.install()
        self.git("switch", "-q", "main")
        self.run_tool("git", "merge", "--no-ff", "--no-edit", "fixture", error="No commits on main")
        self.assertEqual(self.run_tool("git", "rev-parse", "HEAD"), self.base)
        self.git("merge", "--abort")
        self.git("switch", "-qc", "integration")
        self.run_tool("git", "merge", "--no-ff", "--no-edit", "fixture")
        self.assertEqual(
            len(self.run_tool("git", "rev-list", "--parents", "-1", "HEAD").split()), 3
        )

    def test_destination_and_multiple_refs_including_deletion(self):
        remote = self.remote()
        self.install()
        self.stage("change.md", b"updated\n")
        head = self.commit()
        self.run_tool("git", "push", "origin", "HEAD:topic", "HEAD:main", error="no direct updates")
        self.assertEqual(self.run_tool("git", "rev-parse", "main", cwd=remote), self.base)
        self.assertFalse(self.run_tool("git", "branch", "--list", "topic", cwd=remote))
        self.run_tool("git", "push", "origin", ":main", error="no direct updates")
        self.run_tool("git", "push", "origin", "HEAD:topic", "HEAD:second")
        self.assertEqual(self.run_tool("git", "rev-parse", "topic", cwd=remote), head)
        self.run_tool("git", "push", "origin", ":second")
        self.assertFalse(self.run_tool("git", "branch", "--list", "second", cwd=remote))

    def test_new_branch_history_uses_the_actual_receiver(self):
        remote = self.remote()
        self.stage("local.txt", b"-----BEGIN " + b"PRIVATE KEY-----\n")
        leak = self.commit()
        self.git("rm", "-q", "local.txt")
        self.commit()
        # A stale tracking ref must not hide history from a different receiver.
        self.git("update-ref", "refs/remotes/origin/topic", "HEAD")
        self.install()
        self.run_tool("git", "push", "origin", "HEAD:topic", error=leak)
        self.assertFalse(self.run_tool("git", "branch", "--list", "topic", cwd=remote))
        self.run_tool("git", "push", "origin", "fixture", error=leak)
        self.assertEqual(self.run_tool("git", "rev-parse", "fixture", cwd=remote), self.base)

    def test_path_limited_commit_respects_git_alternate_index(self):
        self.install()
        self.stage("public.md", b"publish\n")
        self.stage("other.md", b"unfinished")
        self.run_tool("git", "commit", "-qm", "partial", "--only", "public.md")
        self.assertEqual(self.run_tool("git", "diff", "--cached", "--name-only"), "other.md")
        self.run_tool("git", "commit", "-qm", "unfinished", error="final newline")

    def test_merge_cannot_introduce_unchecked_staged_output(self):
        self.stage("dist/report.txt", b"local output\n")
        self.commit()
        self.git("switch", "-qc", "target", self.base)
        self.install()
        self.run_tool("git", "merge", "--no-ff", "--no-edit", "fixture", error="ignored output")
        self.assertEqual(self.run_tool("git", "rev-parse", "HEAD"), self.base)
        self.git("merge", "--abort")

    def test_invalid_push_input_fails_closed(self):
        self.install()
        for fields in ("short", "topic bad refs/heads/topic invalid"):
            result = subprocess.run(
                [self.hooks / "pre-push"],
                cwd=self.root,
                env=self.env,
                text=True,
                input=fields + "\n",
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid Git pre-push", result.stderr)
