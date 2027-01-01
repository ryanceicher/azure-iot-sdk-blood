"""Check the docs gate against isolated staged files and altered templates."""

import subprocess
from pathlib import Path

from git_fixture import GitFixture

ROOT = Path(__file__).resolve().parents[1]


class DocumentationTests(GitFixture):
    def setUp(self):
        super().setUp()
        paths = (
            subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")[:-1]
        )
        for name in paths:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            # Link targets must be tracked, only docs and forms need content here.
            if name.endswith(".md") or name.startswith(".github/ISSUE_TEMPLATE/"):
                path.write_bytes(
                    subprocess.check_output(["git", "cat-file", "blob", ":" + name], cwd=ROOT)
                )
            else:
                path.touch()
        self.git("add", "-f", ".")

    def check(self, error=None):
        result = subprocess.run(
            [
                ROOT / ".venv/tools/bin/python",
                "-E",
                "-s",
                "-B",
                "-W",
                "error",
                ROOT / "tools/docs.py",
            ],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
        )
        if error:
            self.assertEqual(result.returncode, 1, result)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result)

    def test_links_anchors_and_unindexed_guides(self):
        self.check()
        # Keep the headings referenced from the first-run guide intact.
        readme = (self.root / "README.md").read_bytes()
        for target, error in (
            ("missing.md", "missing file"),
            ("README.md#unknown", "missing heading"),
        ):
            self.stage("README.md", readme + f"\n[bad]({target})\n".encode())
            (self.root / "README.md").write_bytes(readme)
            self.check(error)
            self.git("add", "README.md")
            self.check()
        self.stage("docs/setup.md", b"# Setup\n")
        self.check("Link 'docs/setup.md'")
        self.git("rm", "-qf", "docs/setup.md")
        self.check()

    def test_forms_and_template(self):
        for name, old, new, error in (
            (
                ".github/ISSUE_TEMPLATE/question.yml",
                b"advisories/new",
                b"advisories/new/unavailable",
                "private reporting link",
            ),
            (".github/ISSUE_TEMPLATE/config.yml", b"false", b"true", "private reporting link"),
            (
                ".github/ISSUE_TEMPLATE/bug.yml",
                b"required: true",
                b"required: false",
                "required fields",
            ),
            (".github/ISSUE_TEMPLATE/feature.yml", b"body:", b"body: [", "syntax"),
            (".github/pull_request_template.md", b"## Before", b"## Omitted", "template sections"),
            (".github/pull_request_template.md", b"Reviewed by", b"Removed", "review instructions"),
            (
                "SECURITY.md",
                b"advisories/new",
                b"advisories/new/unavailable",
                "private reporting link",
            ),
        ):
            with self.subTest(name=name):
                original = (self.root / name).read_bytes()
                self.stage(name, original.replace(old, new))
                self.check(error)
                self.stage(name, original)
                self.check()

    def test_reference_links_titles_and_headings_with_code(self):
        readme = (self.root / "README.md").read_bytes()
        for body in ('[see](absent.md "Missing")', "[see][missing]\n\n[missing]: absent.md"):
            with self.subTest(body=body):
                self.stage("README.md", readme + f"\n{body}\n".encode())
                self.check("missing file")
        self.stage("README.md", readme + b"\n# Run `make check`\n\n[Jump](#run-make-check)\n")
        self.check()

    def test_hidden_template_heading_is_missing(self):
        name = ".github/pull_request_template.md"
        data = (self.root / name).read_bytes()
        self.stage(name, data.replace(b"## Before", b"<!--\n## Before\n-->"))
        self.check("template sections")

    def test_compound_comment_cannot_hide_a_required_section(self):
        name = ".github/pull_request_template.md"
        body = (self.root / name).read_bytes()
        self.stage(
            name, body.replace(b"## Before", b"<!-- note --> <!--\n\n## Before\n\n<!-- end -->")
        )
        self.check("HTML")

    def test_index_links_use_decoded_normalized_targets(self):
        self.stage("docs/fixture.md", b"# Start\n")
        self.stage("docs/a β.md", b"# Start\n")
        index = "docs/README.md"
        data = (self.root / index).read_bytes()
        for link in ("./fixture.md", "fixture.md#start", "sub/../fixture.md"):
            with self.subTest(link=link):
                self.stage(
                    index, data + f"\n[Guide]({link})\n\n[Extra](a%20%CE%B2.md#start)\n".encode()
                )
                self.check()
