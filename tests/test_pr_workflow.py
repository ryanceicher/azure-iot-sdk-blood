"""Replay the actual evidence step with a local, credential-free GitHub CLI stub."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_pr_gate import EXAMPLE, HEAD, ISSUE, ROOT

WORKFLOW = ROOT / ".github/workflows/pr-evidence.yml"
TOOLS = ROOT / ".venv/tools"


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = json.loads(
            subprocess.check_output(
                [
                    TOOLS / "bin/python",
                    "-I",
                    "-c",
                    "import json, sys, yaml; print(json.dumps(yaml.load(sys.stdin, yaml.BaseLoader)))",
                ],
                input=WORKFLOW.read_bytes(),
            )
        )
        cls.job = cls.workflow["jobs"]["evidence"]

    def test_read_only_base_parser_on_edits_and_pushes(self):
        self.assertEqual(
            set(self.workflow["on"]["pull_request"]["types"]),
            {"opened", "edited", "synchronize", "reopened", "ready_for_review"},
        )
        self.assertEqual(self.workflow["permissions"], {"contents": "read", "issues": "read"})
        self.assertEqual(self.job["name"], "PR evidence")
        checkout, _, verify = self.job["steps"]
        self.assertEqual(checkout["with"]["ref"], "${{ github.event.pull_request.base.sha }}")
        self.assertEqual(checkout["with"]["persist-credentials"], "false")
        self.assertEqual(verify["shell"], "bash")
        self.assertNotIn("${{", verify["run"])

    def replay(self, body, *, current=None, lookup="issue", login="author", error=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "evidence").symlink_to(TOOLS, target_is_directory=True)
            (root / "tools").symlink_to(ROOT / "tools", target_is_directory=True)
            body += "\n<!-- opaque-value $(echo executed > unsafe) -->\n"
            event = {
                "action": "edited",
                "pull_request": {"head": {"sha": HEAD}, "body": body, "user": {"login": login}},
                "sender": {"login": login},
            }
            (root / "event.json").write_text(json.dumps(event))
            cli = root / "gh"
            cli.write_text(
                """#!/bin/sh
set -eu
test "$1" = api
case "$2" in
    repos/example/repo/issues/42) printf '%s\\n' "$CURRENT" ;;
    repos/example/repo/issues/123)
        test "$3" = --jq
        test "$4" = 'select(has("pull_request") | not) | .url'
        case "$LOOKUP" in
            issue) echo "$GITHUB_API_URL/$2" ;;
            pr) exit 0 ;;
            missing) exit 1 ;;
            moved) echo "$GITHUB_API_URL/repos/elsewhere/repo/issues/123" ;;
            *) exit 2 ;;
        esac ;;
    *) exit 2 ;;
esac
"""
            )
            cli.chmod(0o700)
            result = subprocess.run(
                ["/bin/bash", "-eo", "pipefail", "-c", self.job["steps"][-1]["run"]],
                cwd=root,
                env={
                    "PATH": tmp,
                    "PR_NUMBER": "42",
                    "RUNNER_TEMP": tmp,
                    "GITHUB_REPOSITORY": "example/repo",
                    "GITHUB_API_URL": "https://api.example.invalid",
                    "GITHUB_EVENT_PATH": str(root / "event.json"),
                    "CURRENT": json.dumps({"body": body if current is None else current}),
                    "LOOKUP": lookup,
                },
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertFalse((root / "unsafe").exists())
            self.assertNotIn("opaque-value", result.stdout + result.stderr)
            if error:
                self.assertNotEqual(result.returncode, 0, result)
                self.assertIn(error, result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result)

    def test_issue_identity_and_edited_body(self):
        for lookup in ("pr", "missing", "moved"):
            with self.subTest(lookup=lookup):
                self.replay(EXAMPLE, lookup=lookup, error="accessible issue")
        self.replay(EXAMPLE, current="replaced description", error="Description changed")
        self.replay(EXAMPLE)

    def test_review_matches_head_and_observations_are_required(self):
        for original in (HEAD, "## Before", "## After"):
            with self.subTest(original=original):
                self.replay(EXAMPLE.replace(original, ""), error="PR evidence incomplete")

    def test_only_maintainer_can_skip_issue_lookup(self):
        waiver = "Issue exception approved by @ryanceicher — repair a broken link"
        body = EXAMPLE.replace(ISSUE, waiver)
        self.replay(body, error="Only the maintainer")
        self.replay(body, login="ryanceicher", lookup="missing")
