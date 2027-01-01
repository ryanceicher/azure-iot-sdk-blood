"""Offline failure paths for the opt-in release candidate check."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import candidate_offline as offline
    import check_candidate as candidate


class CandidateTests(unittest.TestCase):
    def test_revision_mismatch_stops_before_toolchain_and_fetch(self):
        output = io.StringIO()
        with (
            patch.object(sys, "argv", ["check", "--public", "--rev", "a" * 40]),
            patch.object(candidate, "run", return_value="b" * 40) as run,
            patch.object(candidate.tool, "locked_toolchain") as lock,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(candidate.main(), 1)
        self.assertEqual(run.call_count, 1)
        lock.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()), {"step": "candidate", "status": "failed"})

    def test_child_diagnostics_do_not_enter_evidence(self):
        output = io.StringIO()
        failure = subprocess.CalledProcessError(1, ["git", "/private/path"], stderr="contents")
        with (
            patch.object(sys, "argv", ["check", "--public", "--rev", "a" * 40]),
            patch.object(candidate, "run", side_effect=failure),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(candidate.main(), 1)
        self.assertEqual(json.loads(output.getvalue()), {"step": "candidate", "status": "failed"})

    def test_offline_fetch_cannot_rewrite_lock(self):
        def change(cwd, env, exe, action, *args):
            if action == "pkg":
                (cwd / "package.lock").write_bytes(b"different")
            else:
                (cwd / "app").write_bytes(b"executable")

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(candidate, "run", side_effect=change),
            patch.object(candidate, "installed_path", return_value="lib"),
        ):
            work = Path(temp)
            project = work / "initial/filter"
            project.mkdir(parents=True)
            for name in ("package.blood", "main.blood", "package.lock"):
                (project / name).write_bytes(b"fixture")
            with self.assertRaisesRegex(ValueError, "lock changed"):
                candidate.build(work, {}, "blood", "a" * 40, "file:///fixture", "filter", True)

    def test_rebuilt_binary_and_lock_must_both_match(self):
        initial = {name: {"lock_sha256": "a", "binary_sha256": "b"} for name in candidate.EXAMPLES}
        candidate.compare(initial, initial)
        for name in candidate.EXAMPLES:
            for key in initial[name]:
                other = {**initial, name: {**initial[name], key: "changed"}}
                with self.subTest(name=name, key=key), self.assertRaisesRegex(ValueError, name):
                    candidate.compare(initial, other)

    def test_early_peer_close_retains_checkpoint(self):
        for fault in (EOFError, IndexError, KeyError):
            with self.subTest(fault=fault):
                self.check_disconnect(fault)

    def check_disconnect(self, fault):
        output = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as work,
            contextlib.chdir(work),
            patch.object(offline.socket, "if_nameindex", return_value=[(1, "lo")]),
            patch.object(offline.subprocess, "run"),
            patch.object(offline, "build", return_value={"binary_sha256": "x"}),
            patch.object(offline, "digest", return_value="x"),
            patch.object(offline, "exchange", side_effect=fault("private detail")),
            contextlib.redirect_stdout(output),
        ):
            offline.main("blood", "a" * 40, "file:///fixture")
        record = json.loads(output.getvalue())
        self.assertEqual(record["step"], "simulate-filter")
        self.assertEqual(record["simulated"], {})
        self.assertNotIn("private detail", output.getvalue())
