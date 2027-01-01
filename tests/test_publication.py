"""Regression tests use generated values and never depend on Azure credentials."""

import base64
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

from git_fixture import GitFixture

SCRIPT = Path(__file__).resolve().parents[1] / "tools/publication.py"
MARKER = base64.b64encode(bytes(range(32)))
TOKEN = b"SharedAccessSignature " + b"sr=example.invalid&sig=" + MARKER + b"&se=0"


class PublicationTests(GitFixture):
    def setUp(self):
        super().setUp()
        self.stage("tools/gitleaks.toml", SCRIPT.with_name("gitleaks.toml").read_bytes())

    def scan(self, *args, problem=None, script=SCRIPT):
        result = subprocess.run(
            [sys.executable, "-E", "-s", "-B", "-W", "error", script, *args],
            cwd=self.root,
            env=self.env,
            capture_output=True,
        )
        self.assertNotIn(MARKER, result.stdout + result.stderr)
        if problem:
            self.assertEqual(result.returncode, 1, result)
            self.assertIn(problem.encode(), result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result)
            self.assertIn(b"unique blobs", result.stdout)

    def test_staged_credentials_cannot_be_hidden_by_working_files_or_comments(self):
        for kind, pattern in (
            (
                "connection",
                b"HostName=example.invalid;DeviceId=test;ModuleId=demo;SharedAccessKey=" + MARKER,
            ),
            ("SAS", TOKEN),
            ("encoded", TOKEN.replace(b" ", b"%20").replace(b"=", b"%3D")),
            ("private key", b"-----BEGIN " + b"PRIVATE KEY-----\n" + MARKER),
        ):
            with self.subTest(kind=kind):
                self.stage("settings.txt", pattern + b" # gitleaks:allow\n")
                (self.root / "settings.txt").write_bytes(b"clean\n")
                self.scan("index", problem="possible secret in blob")
                self.git("add", "settings.txt")
                self.scan("index")

    def test_credential_removed_before_tip(self):
        base = self.commit()
        self.stage("settings.txt", TOKEN + b"\n")
        leak = self.commit()
        self.git("rm", "-q", "settings.txt")
        tip = self.commit()
        self.scan("index")
        self.scan("history", "--tip", tip, "--base", base, problem=leak)
        self.scan("history", "--tip", tip, problem=leak)
        self.scan("history", "--tip", base)

    def test_message_only_leak(self):
        tip = self.commit(TOKEN.decode())
        self.scan("history", "--tip", tip, problem=f"commit message {tip}")

    def test_earlier_readme_needs_no_later_ignore_file(self):
        self.git("rm", "-qf", ".gitignore", "tools/gitleaks.toml")
        self.stage("README.md", b"Project\n")
        self.scan("history", "--tip", self.commit())

    def test_changed_policy_does_not_allow_an_intermediate_deployment(self):
        self.stage(".gitignore", b"\n")
        self.stage("deployment.amd64.json", b"{}\n")
        generated = self.commit()
        self.git("rm", "-q", "deployment.amd64.json")
        self.stage("deployment.template.json", b"{}\n")
        tip = self.commit()
        self.scan("history", "--tip", tip, problem=f"{generated} contains ignored output")
        self.scan("index")

    def test_multiple_tips_and_bases(self):
        base = self.commit()
        self.stage("info.md", b"OK\n")
        first = self.commit()
        self.git("switch", "-qc", "second", base)
        self.stage("secret.txt", TOKEN + b"\n")
        second = self.commit()
        self.scan("history", "--tip", first, "--tip", second, "--base", base, problem=second)
        self.scan("history", "--tip", first, "--base", base, "--base", second)

    def test_opaque_file_names_and_failed_scanner(self):
        self.stage("example.txt", TOKEN + b"\n")
        self.env["GITLEAKS_CONFIG_TOML"] = 'title = "empty"'
        self.stage(".gitleaks.toml", b'title = "empty"\n')
        self.scan("index", problem="possible secret")
        # Use a disposable policy tree, never change the real installed scanner.
        tool_dir = self.root / "policy/tools"
        tool_dir.mkdir(parents=True)
        for name in ("publication.py", "repo.py", "gitleaks.toml"):
            shutil.copyfile(SCRIPT.with_name(name), tool_dir / name)
        binary = self.root / "policy/.venv/tools/bin/gitleaks"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"corrupt")
        self.scan("index", problem="incorrect gitleaks digest", script=tool_dir / SCRIPT.name)

    def test_history_refuses_unknown_or_invalid_ranges(self):
        self.scan("history", "--tip", "HEAD", problem="full Git object IDs")
        self.scan("history", "--tip", "f" * 40, problem="Publication check failed")

    def test_only_staged_ignore_rules_count_locally(self):
        self.stage(".gitignore", b"*.out\n")
        self.stage("fixture.out", b"output\n")
        (self.root / ".gitignore").write_bytes(b"\n")
        self.scan("index", problem="ignored output")
        self.git("add", ".gitignore")
        (self.root / ".gitignore").write_bytes(b"*.out\n")
        self.scan("index")

    def test_non_commit_objects_cannot_silently_select_nothing(self):
        oid = subprocess.check_output(
            ["git", "rev-parse", ":.gitignore"], cwd=self.root, env=self.env, text=True
        ).strip()
        self.scan("history", "--tip", oid, problem="only commit IDs")

    def test_replacement_object_cannot_mask_the_original(self):
        base = self.commit()
        self.stage("data.md", TOKEN + b"\n")
        leak = self.commit()
        self.git("replace", leak, base)
        self.scan("history", "--tip", leak, problem=leak)

    def test_text_with_document_header_is_scanned_in_blobs_and_messages(self):
        parent = self.commit()
        for header in (b"%PDF-1.4", b"%!PS-Adobe-3.0"):
            text = header + b"\n" + TOKEN + b"\n"
            with self.subTest(header=header, source="message"):
                self.stage("sample.txt", header + b"\nclean\n")
                tip = self.commit(text.decode())
                self.scan(
                    "history",
                    "--tip",
                    tip,
                    "--base",
                    parent,
                    problem="possible secret in commit message",
                )
                parent = tip
            with self.subTest(header=header, source="file"):
                self.stage("sample.txt", text)
                self.scan("index", problem="possible secret in blob")

    def test_only_staged_scanner_rules_count_locally(self):
        rules = self.root / "tools/gitleaks.toml"
        original = rules.read_bytes()
        extra = (
            b'\n[[rules]]\nid = "fixture"\ndescription = "fixture"\nregex = "fixture-value-123"\n'
        )
        self.stage("tools/gitleaks.toml", original + extra)
        self.stage("data.md", b"fixture-value-123\n")
        rules.write_bytes(original)
        self.scan("index", problem="possible secret")
        self.git("add", "tools/gitleaks.toml")
        rules.write_bytes(original + extra)
        self.scan("index")
        self.git("rm", "-qf", "tools/gitleaks.toml")
        self.scan("index", problem="stage tools/gitleaks.toml")

    def test_form_encoded_authorization_field(self):
        authorization = urlencode({"Authorization": TOKEN})
        self.stage("data.txt", authorization.encode() + b"\n")
        with self.subTest(source="index"):
            self.scan("index", problem="possible secret in blob")
        data_commit = self.commit()
        with self.subTest(source="history"):
            self.scan("history", "--tip", data_commit, problem=data_commit)
        self.git("rm", "-q", "data.txt")
        message_commit = self.commit(authorization)
        with self.subTest(source="message"):
            self.scan(
                "history",
                "--tip",
                message_commit,
                "--base",
                data_commit,
                problem=f"commit message {message_commit}",
            )
