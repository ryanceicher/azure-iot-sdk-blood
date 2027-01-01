"""Exercise the public Markdown parser without contacting GitHub."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEAD = "e" * 40
ISSUE = "Closes #123"
EXAMPLE = f"""{ISSUE}

## Scope
Prevent ignored reports entering the index.

## Before
The base accepted a forced report.

## After
The check rejected the report and passed after cleanup.

## Commands
```sh
make check
```

## Independent review
Reviewed by independent local reviewer
Reviewed head `{HEAD}`
Outcome The reviewer confirmed failure and recovery.
"""


class EvidenceTests(unittest.TestCase):
    def check(self, body, *, valid=False):
        sentinel = "opaque-private-text"
        result = subprocess.run(
            [
                ROOT / ".venv/tools/bin/python",
                "-I",
                "-B",
                "-W",
                "error",
                ROOT / "tools/pr_gate.py",
                "--head",
                HEAD,
            ],
            input=f"{body}\n<!-- {sentinel} -->\n",
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0 if valid else 1, result)
        self.assertNotIn(sentinel, result.stderr + result.stdout)
        if not valid:
            self.assertIn("PR evidence incomplete", result.stderr)

    def test_accepts_visible_complete_evidence(self):
        self.check(EXAMPLE, valid=True)
        self.check(EXAMPLE.replace("```sh\nmake check\n```", "`make check`"), valid=True)

    def test_template_and_placeholders(self):
        self.check((ROOT / ".github/pull_request_template.md").read_text())
        for label, value in (
            ("The base accepted a forced report.", "Looks fine."),
            ("The check rejected the report and passed after cleanup.", "All tests pass"),
            ("make check", "# not a command"),
            ("independent local reviewer", "TBD"),
            ("The reviewer confirmed failure and recovery.", "pending"),
            ("Prevent ignored reports entering the index.", "N/A"),
        ):
            with self.subTest(value=value):
                self.check(EXAMPLE.replace(label, value))

    def test_hidden_issue_or_proof_is_not_evidence(self):
        for value in (
            ISSUE,
            "The base accepted a forced report.",
            "Outcome The reviewer confirmed failure and recovery.",
        ):
            for hidden in (
                f"<!-- {value} -->",
                f"    {value}",
                f"> {value}",
                f"~~{value}~~",
                f"```\n{value}\n```",
                f"<div hidden>{value}</div>",
            ):
                with self.subTest(hidden=hidden):
                    self.check(EXAMPLE.replace(value, hidden))
        self.check(EXAMPLE.replace(ISSUE, f"`{ISSUE}`"))

    def test_issue_scope_and_exception(self):
        for bad in (
            "Closes #0",
            "Closes owner/elsewhere#1",
            f"{ISSUE}\nCloses #3",
            "No issue",
            "Issue exception approved by @ryanceicher — pending",
        ):
            self.check(EXAMPLE.replace(ISSUE, bad))
        self.check(
            EXAMPLE.replace(
                ISSUE, "Issue exception approved by @ryanceicher — correction of a broken link"
            ),
            valid=True,
        )

    def test_reviewed_head_and_sections_are_unambiguous(self):
        for wrong in ("", "b" * 40, HEAD[:7]):
            self.check(EXAMPLE.replace(HEAD, wrong))
        self.check(EXAMPLE + f"Reviewed head {HEAD}\n")
        self.check(EXAMPLE + "\n## After\nAnother result was observed.\n")
        self.check(
            EXAMPLE.replace(
                "The base accepted a forced report.",
                "The check rejected the report and passed after cleanup.",
            )
        )

    def test_event_mode_outputs_only_a_number_or_authorized_exception(self):
        reason = "Issue exception approved by @ryanceicher — repair a broken link"
        for login, body, expected in (
            ("contributor", EXAMPLE, "123"),
            ("contributor", EXAMPLE.replace(ISSUE, reason), None),
            ("ryanceicher", EXAMPLE.replace(ISSUE, reason), "exempt"),
            ("ryanceicher", EXAMPLE.replace(HEAD, "0" * 40), None),
            ("contributor", None, None),
        ):
            pr = {"body": body, "head": {"sha": HEAD}, "user": {"login": login}}
            with self.subTest(login=login, expected=expected), tempfile.TemporaryDirectory() as tmp:
                event = Path(tmp) / "event.json"
                event.write_text(json.dumps({"pull_request": pr, "sender": {"login": login}}))
                result = subprocess.run(
                    [
                        ROOT / ".venv/tools/bin/python",
                        "-I",
                        "-B",
                        ROOT / "tools/pr_gate.py",
                        "--event",
                        event,
                    ],
                    capture_output=True,
                    text=True,
                )
                if expected:
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout, expected + "\n")
                else:
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(result.stdout, "")

    def test_reference_definitions_cannot_hide_evidence(self):
        self.check(
            EXAMPLE.replace(
                "The base accepted a forced report.",
                "[before]: # (The base accepted a forced report.)",
            )
        )
        self.check(EXAMPLE.replace(ISSUE, "[issue]: # (\n" + ISSUE + "\n)"))
        self.check(EXAMPLE.replace("Reviewed by", "[review]: # (\nReviewed by") + ")\n")

    def test_non_maintainer_edit_cannot_add_a_waiver(self):
        reason = "Issue exception approved by @ryanceicher — documented reason for this change"
        pr = {
            "body": EXAMPLE.replace(ISSUE, reason),
            "head": {"sha": HEAD},
            "user": {"login": "ryanceicher"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "edit.json"
            event.write_text(
                json.dumps(
                    {"action": "edited", "sender": {"login": "someone-else"}, "pull_request": pr}
                )
            )
            result = subprocess.run(
                [
                    ROOT / ".venv/tools/bin/python",
                    "-I",
                    ROOT / "tools/pr_gate.py",
                    "--event",
                    event,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 1, result)
            self.assertEqual(result.stdout, "")

    def test_completed_real_template(self):
        body = (ROOT / ".github/pull_request_template.md").read_text()
        replacements = [
            "Closes #123",
            "Keep reports out of version control.",
            "The base accepted a forced report.",
            "The new gate rejected the report.",
            "`make check`",
            "Independent reviewer",
            HEAD,
            "Verified both negative and positive cases.",
        ]
        for value in replacements:
            start = body.index("<!--")
            end = body.index("-->", start) + 3
            body = body[:start] + value + body[end:]
        self.check(body, valid=True)

    def test_compound_and_unterminated_html_comments_cannot_hide_a_pr(self):
        for opener in ("<!-- note --> <!--", "<!-- note --!> <!--", "<!-- note --> <div hidden>"):
            with self.subTest(opener=opener):
                self.check(f"{opener}\n\n{EXAMPLE}\n<!-- end -->")
        self.check("<!-- a complete standalone comment -->\n\n" + EXAMPLE, valid=True)
