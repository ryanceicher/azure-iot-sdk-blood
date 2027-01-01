"""The simulation record identifies the SDK root, never an enclosing repository."""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from git_fixture import GitFixture

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    from verify_edge import source_identity


class SourceIdentityTests(GitFixture):
    def test_standalone_and_nested_exports_need_no_git(self):
        self.commit()
        nested = self.root / "dist/export"
        nested.mkdir(parents=True)
        with tempfile.TemporaryDirectory() as folder:
            for root in (Path(folder), nested):
                with self.subTest(root=root), patch.dict(os.environ, PATH=""):
                    self.assertEqual(
                        source_identity(root), {"source": "export", "head": None, "dirty": None}
                    )

    def test_checkout_and_linked_worktree_ignore_inherited_git_selection(self):
        head = self.commit()
        linked = self.root / "dist/linked"
        self.git("worktree", "add", "-q", "--detach", str(linked), head)
        with patch.dict(os.environ, GIT_DIR="invalid", GIT_INDEX_FILE="other-index"):
            for root in (self.root, linked):
                with self.subTest(root=root):
                    self.assertEqual(
                        source_identity(root), {"source": "git", "head": head, "dirty": False}
                    )
                    (root / ".gitignore").write_text("/dist/\n")
                    self.assertEqual(
                        source_identity(root), {"source": "git", "head": head, "dirty": True}
                    )
