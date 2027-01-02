"""Negative MQTT handshakes must fail for the expected reason."""

import contextlib
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import edge_peer
    import verify_edge


class PeerDeadlineTests(unittest.TestCase):
    def test_listener_and_tls_handshake_share_the_remaining_case_budget(self):
        listener, conn, tls = Mock(), MagicMock(), Mock()
        listener.accept.return_value = conn, None
        tls.wrap_socket.side_effect = TimeoutError()
        with (
            patch.object(edge_peer, "certificate", return_value=(tls, "")),
            patch.object(edge_peer.time, "monotonic", side_effect=[10.25, 10.75]),
        ):
            lab = edge_peer.Lab(None, listener, Mock(server_address="socket"), deadline=11)
            with self.assertRaises(TimeoutError), lab.accept(timeout=8):
                self.fail("unexpected TLS connection")
        listener.settimeout.assert_called_once_with(0.75)
        conn.settimeout.assert_called_once_with(0.25)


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
