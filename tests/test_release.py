"""Release jobs have no publisher. Rehearse with an ephemeral key on local files only."""

import json
import os
import re
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from test_bundle import ROOT, BundleFixture

with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
    import inventory
    import rehearse_release as release


class ReleaseTests(BundleFixture):
    def test_interruption_retry_and_isolated_signature_check(self):
        candidate = self.stage("source")
        unsigned = inventory.installed_files(candidate)
        report = release.exercise(self.root, unsigned, self.tag, self.rev)
        self.assertIs(report["published"], False)
        self.assertEqual(report["authorization"], "synthetic")
        self.assertEqual(report["retry"], {"before": 2, "after": 5, "identical": True})
        self.assertEqual(
            set(report["blocked"]),
            {
                "missing authorization",
                "stale candidate",
                "missing, stale or failed check",
                "reserved or published tag",
                "unapproved checksums",
                "draft diverged",
                "signature rejected",
                "signature file changed",
                "unexpected source",
                "asset digest mismatch",
                "unexpected project",
                "standalone verification failed",
            },
        )
        inventory.verify(candidate, unsigned)
        incoming = self.root / "fresh-download"
        approved = release.approvals(inventory.installed_files(incoming))
        # A second valid key for the right principal still cannot verify this signature.
        different = self.root / "different"
        different.mkdir()
        _, allowed = release.signer(different)
        with self.assertRaisesRegex(ValueError, "signature rejected"):
            release.consumer(incoming, allowed, self.tag, self.rev, approved)
        (incoming / "SHA256SUMS").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "signature rejected"):
            release.consumer(incoming, self.root / "allowed", self.tag, self.rev, approved)

    def test_documented_shell_guards_require_all_three_approved_entries(self):
        candidate = self.stage("downloads")
        key, allowed = release.signer(self.root)
        sums = candidate / "SHA256SUMS"
        original = sums.read_bytes()
        signature = candidate / "SHA256SUMS.sig"
        guides = ["bundle.md", "release.md"]
        if (ROOT / "docs/quickstart.md").exists():
            guides.append("quickstart.md")
        for guide in guides:
            document = (ROOT / "docs" / guide).read_text()
            blocks = re.findall(r"```sh\n(.*?)```", document, re.S)
            (guard,) = [
                b.split("python3 -I -B verify_bundle.py")[0]
                for b in blocks
                if "python3 -I -B verify_bundle.py" in b
            ]
            # Execute only the documented checks. No downloaded code or build step.
            guard = guard.split("destination=$(mktemp -d)")[0]
            for incomplete in (False, True):
                data = b"".join(original.splitlines(keepends=True)[:2]) if incomplete else original
                sums.write_bytes(data)
                signature.write_bytes(release.sign(self.root, key, data))
                env = dict(
                    PATH=os.defpath,
                    HOME=str(self.root),
                    TMPDIR=str(self.root),
                    expected_sums=release.digest(data),
                    expected_sig=release.digest(signature.read_bytes()),
                    allowed=str(allowed),
                    rev=self.rev,
                )
                for wrong_digest in (False, True):
                    if wrong_digest:
                        env["expected_sums"] = "0" * 64
                    with self.subTest(guide=guide, incomplete=incomplete, wrong=wrong_digest):
                        result = subprocess.run(
                            ["sh", "-c", guard],
                            cwd=candidate,
                            env=env,
                            capture_output=True,
                            timeout=10,
                        )
                        self.assertEqual(
                            result.returncode == 0, not incomplete and not wrong_digest
                        )

    def test_missing_mixed_or_skipped_checks_fail_closed(self):
        checks = dict.fromkeys(release.CHECKS, (self.rev, "success"))
        assets = {"SHA256SUMS": b"reviewed"}
        approval = release.Snapshot(
            self.rev, self.rev, checks, release.digest(assets["SHA256SUMS"])
        )
        release.preflight(approval, self.rev, assets)
        for change in (
            dict(approved="a" * 40),
            dict(project="other"),
            dict(checks={}),
            dict(checks={**checks, "Repository": ("b" * 40, "success")}),
            dict(checks={**checks, "Another required check": (self.rev, "skipped")}),
            dict(checks={**checks, "Blood Linux AMD64": (self.rev, "pending")}),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                release.preflight(replace(approval, **change), self.rev, assets)

    def test_changed_candidate_stops_before_signing(self):
        pristine = self.stage("pristine")
        changed = self.stage("changed")
        (changed / "manifest.json").write_bytes(b"changed")

        def restage(path, tag, revision):
            inventory.stage(path, inventory.installed_files(pristine))

        with (
            patch.object(release.stage_bundle, "stage", restage),
            patch.object(release, "signer") as signer,
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            release.rehearse(changed, self.tag, self.rev)
        signer.assert_not_called()


class WorkflowPermissionsTests(unittest.TestCase):
    def test_only_pinned_read_only_pr_jobs(self):
        workflows = ROOT / ".github/workflows"
        paths = sorted(workflows.iterdir())
        self.assertEqual([path.name for path in paths], ["ci.yml", "pr-evidence.yml"])
        for path in paths:
            workflow = json.loads(
                subprocess.check_output(
                    [
                        ROOT / ".venv/tools/bin/python",
                        "-I",
                        "-c",
                        "import json, sys, yaml; print(json.dumps(yaml.load(sys.stdin, yaml.BaseLoader)))",
                    ],
                    input=path.read_bytes(),
                )
            )
            self.assertIn("pull_request", workflow["on"])
            self.assertLessEqual(set(workflow["on"]), {"pull_request", "push"})
            self.assertTrue(workflow["permissions"])
            self.assertEqual(set(workflow["permissions"].values()), {"read"})
            self.assertNotIn("secrets.", path.read_text().lower())
            for job in workflow["jobs"].values():
                self.assertNotIn("permissions", job)
                self.assertNotIn("environment", job)
                for step in job["steps"]:
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"^actions/checkout@[a-f0-9]{40}$")
                        self.assertEqual(step["with"]["persist-credentials"], "false")
