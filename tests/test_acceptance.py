"""Offline guards for the opt-in Edge laboratory. No engine, sockets or cloud."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import acceptance_fixture as fixture
    import check_acceptance as check


class AcceptanceTests(unittest.TestCase):
    def test_unrelated_deployments_are_refused(self):
        request = dict(
            name=fixture.HUB,
            type="docker",
            config=dict(settings=dict(image=fixture.image(fixture.HUB))),
        )
        self.assertTrue(fixture.allowed(request))
        self.assertFalse(fixture.allowed({**request, "name": "other"}))
        self.assertFalse(fixture.allowed({**request, "type": "custom"}))
        request["config"]["env"] = [{"key": "routes__foreign", "value": "ignored"}]
        self.assertFalse(fixture.allowed(request))
        request["config"]["env"] = []
        request["config"]["settings"]["image"] = "another-image"
        self.assertFalse(fixture.allowed(request))
        self.assertEqual(fixture.deployment()["modules"], {})

    def test_independent_upstream_requires_a_fresh_report(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(fixture, "CONTROL", Path(folder)),
        ):
            for generation in (1, 2):
                if generation == 2:
                    (Path(folder) / "restart").touch()
                _, data = fixture.twin("board/relay", fixture.GET, b"")
                self.assertEqual(json.loads(data)["desired"]["sample"], 41 + generation)
                with self.assertRaises(ValueError):
                    fixture.twin(
                        "board/relay",
                        fixture.REPORT,
                        json.dumps({"observed": 40 + generation}).encode(),
                    )
                value = {"observed": 41 + generation}
                fixture.twin("board/relay", fixture.REPORT, json.dumps(value).encode())
                _, data = fixture.twin("board/relay", fixture.GET, b"")
                self.assertEqual(json.loads(data)["reported"]["observed"], 41 + generation)
            with self.assertRaises(ValueError):
                fixture.twin("board/probe", fixture.REPORT, b'{"observed":43}')

    def test_reject_stale_misclassified_or_unredacted_evidence(self):
        data = dict(
            sessions=2,
            probe_ready=True,
            twin_readback=43,
            module=200,
            application=404,
            device=207,
            unavailable_gateway=404,
            deadline=True,
            recovered_device=207,
        )
        self.assertEqual(check.validate(data, 1), 2)
        for change in (
            dict(sessions=1),
            dict(twin_readback=42),
            dict(deadline=1),
            dict(raw="marker"),
            dict(unavailable_gateway=200),
            dict(recovered_device=0),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check.validate({**data, **change}, 1)

    def test_build_must_match_head_and_image_digest(self):
        data = dict(
            Os="linux",
            Architecture="amd64",
            Digest="sha256:" + "1" * 64,
            Id="2" * 64,
            Config=dict(User="10001:10001", Labels={check.REVISION: "a" * 40}),
        )
        with patch.object(check, "podman", return_value=json.dumps([data])):
            check.inspect("candidate", head="a" * 40)
            with self.assertRaises(ValueError):
                check.inspect("candidate", head="b" * 40)
            with self.assertRaises(ValueError):
                check.inspect("runtime", digest="sha256:" + "3" * 64)

    def test_interrupted_cleanup_is_label_scoped_and_verified(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(check, "podman") as pod:
            report = {}
            lab = check.Laboratory(Path(folder), report)
            lab.cancel()
            with self.assertRaises(InterruptedError):
                lab.checkpoint()
            cid, nid = "a" * 64, "b" * 64
            pod.side_effect = [cid, "", nid, "", "", ""]
            lab.cleanup()
            calls = [call.args for call in pod.call_args_list]
            self.assertTrue(all("label=" + lab.label in calls[k] for k in (0, 2, 4, 5)))
            self.assertEqual(calls[1][-1], cid)
            self.assertEqual(calls[3], ("network", "rm", nid))
            self.assertTrue(report["restored_empty_lab"])
            pod.side_effect = ["", "", cid, ""]
            with self.assertRaises(ValueError):
                lab.cleanup()

    def test_cleanup_continues_after_failed_removal(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(check, "podman") as pod:
            lab = check.Laboratory(Path(folder), {})
            pod.side_effect = [
                "first second",
                subprocess.CalledProcessError(1, "rm"),
                "",
                "network-id",
                "",
                "first",
                "",
            ]
            with self.assertRaises(ValueError):
                lab.cleanup()
            self.assertFalse(lab.report["restored_empty_lab"])
            self.assertEqual(pod.call_args_list[2].args[-1], "second")
            self.assertEqual(pod.call_args_list[4].args, ("network", "rm", "network-id"))
            self.assertEqual(pod.call_count, 7)

    def test_private_mount_traversal_with_restrictive_umask(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mask = os.umask(0o077)
            try:
                check.generate(root)
            finally:
                os.umask(mask)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            self.assertEqual((root / "hub").stat().st_mode & 0o777, 0o755)
            for file in ("hub.pem", "hub.key", "ca.pem"):
                self.assertEqual((root / "hub" / file).stat().st_mode & 0o777, 0o644)

    def test_interruption_reaps_an_active_build_and_prevents_next_target(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(check, "run"),
            patch.object(check.subprocess, "Popen") as popen,
        ):
            lab = check.Laboratory(Path(folder), {})
            child = popen.return_value.__enter__.return_value
            child.poll.return_value = None
            with (
                patch.object(check.time, "sleep", side_effect=lab.cancel),
                self.assertRaises(InterruptedError),
            ):
                check.build(lab.root, "a" * 40, lab.checkpoint)
            popen.assert_called_once()
            child.terminate.assert_called_once()
            child.wait.assert_called_once()

    def test_reconnect_alone_cannot_prove_a_new_gateway_process(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(check, "podman") as pod:
            lab = check.Laboratory(Path(folder), {})
            lab.containers[check.HUB] = "hub-id"
            pod.side_effect = ["same", "", "same"]
            with self.assertRaises(ValueError):
                lab.restart_hub()
            self.assertNotIn("hub_process_restarted", lab.report)
