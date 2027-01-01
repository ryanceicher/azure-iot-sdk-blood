"""Negative MQTT handshakes must fail for the expected reason."""

import contextlib
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import verify_edge


class TLSRejectionTests(unittest.TestCase):
    def setUp(self):
        self.lab = Mock(sessions=[])
        self.lab.workload.trust_requests = 1
        self.child = Mock(returncode=0)
        self.child.communicate.return_value = (b"", b"")
        self.lab.run.return_value = contextlib.nullcontext(self.child)
        self.lab.accept.side_effect = ssl.SSLZeroReturnError()
        certificate = patch.object(verify_edge, "certificate", return_value=(None, "fixture"))
        certificate.start()
        self.addCleanup(certificate.stop)

    def test_clean_closure_checks_both_handshake_failures_and_child(self):
        for wrong_name in (False, True):
            with self.subTest(wrong_name=wrong_name):
                verify_edge.bad_tls(self.lab, None, wrong_name)
        self.assertEqual(self.child.communicate.call_count, 2)

    def test_unrelated_error_or_accepted_connection_is_fatal(self):
        self.lab.accept.side_effect = ssl.SSLError()
        with self.assertRaisesRegex(ValueError, "unexpected TLS error"):
            verify_edge.bad_tls(self.lab, None, False)
        self.lab.accept.side_effect = None
        self.lab.accept.return_value = contextlib.nullcontext()
        with self.assertRaisesRegex(ValueError, "invalid TLS peer was accepted"):
            verify_edge.bad_tls(self.lab, None, False)

    def test_clean_closure_cannot_hide_a_bad_outcome(self):
        self.child.returncode = 1
        with self.assertRaisesRegex(ValueError, "module exited"):
            verify_edge.bad_tls(self.lab, None, False)
        self.child.returncode = 0
        for sessions, requests in [([{}], 1), ([], 0), ([], 2)]:
            self.lab.sessions = sessions
            self.lab.workload.trust_requests = requests
            with (
                self.subTest(sessions=sessions, requests=requests),
                self.assertRaisesRegex(ValueError, "expected failed TLS handshake"),
            ):
                verify_edge.bad_tls(self.lab, None, False)
