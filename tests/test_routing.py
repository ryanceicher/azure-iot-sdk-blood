"""Offline mutations of the route control and redacted receipt ledger."""

import io
import json
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlencode

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "tools"), *sys.path]):
    import check_acceptance
    import check_routing
    from check_routing import RoutingLab
    from routing_probe import CASES, INPUT, account, observed, payload, properties


def topic(key):
    fields = {**properties(key), "$.cdid": "board", "$.cmid": "filter"}
    return INPUT + fields["kind"] + "/" + urlencode(fields, quote_via=quote)


def receipt(key):
    return observed(topic(key), payload(key))


def evidence(phase):
    keys = list(CASES[phase])
    queued = [k for k in keys if k != 3]
    received = [receipt(k) for k in queued if k != 6]
    return dict(
        source_pubacks=keys,
        received=received,
        before=dict(
            reopened=False,
            accepted=[1, 2, 3, 9],
            queued=[1, 2],
            acknowledged=[1, 2],
            deferred=[9],
            drained=[],
        ),
        elapsed_ms=[50] * len(keys),
        ledger=dict(
            accepted=keys.copy(),
            withheld=[k for k in keys if k == 3],
            deferred=[k for k in keys if k == 9],
            drained=[k for k in keys if k == 9],
            queued=queued,
            acknowledged=queued.copy(),
            reopened=4 in keys,
        ),
    )


class RoutingTests(unittest.TestCase):
    def test_missing_route_changes_only_the_named_output(self):
        routes = {}
        for phase in CASES:
            with tempfile.TemporaryDirectory() as tmp:
                routes[phase] = RoutingLab(Path(tmp), {"phase": phase}).routes()
        self.assertEqual(routes["normal"], routes["restored"])
        routes["normal"].pop("routes__named")
        self.assertEqual(routes["normal"], routes["missing_route"])

    def test_gateway_ack_with_no_sink_receipt(self):
        run = evidence("missing_route")
        result = account("missing_route", run)
        self.assertEqual(result["output_pubacks"], [7, 6])
        self.assertEqual(result["missing_at_sink"], [6])
        run["received"].append(receipt(6))
        with self.assertRaises(ValueError):
            account("missing_route", run)

    def test_fresh_transfer_required_after_restoration(self):
        run = evidence("restored")
        run["received"] = []
        with self.assertRaises(ValueError):
            account("restored", run)

    def test_reject_payload_route_source_property_or_digest_change(self):
        original = topic(1)
        for altered, body in (
            (original, b"other"),
            (original.replace("/plain/", "/named/"), payload(1)),
            (original.replace("filter", "source"), payload(1)),
            (original + "&tag=duplicate", payload(1)),
            (original.replace("trace-1", "trace-2"), payload(1)),
        ):
            with self.assertRaises(ValueError):
                observed(altered, body)
        run = evidence("normal")
        run["received"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            account("normal", run)

    def test_duplicates_and_redelivery_are_counted(self):
        run = evidence("normal")
        for name in ("accepted", "queued", "acknowledged"):
            run["ledger"][name].append(4)
        run["received"].append(receipt(4))
        result = account("normal", run)
        self.assertEqual(result["repeated_inputs"], {"4": 1})
        self.assertEqual(result["duplicate_receipts"], {"4": 1})
        self.assertEqual(result["accepted_after_refusal"], [4, 4])
        self.assertEqual(result["missing_at_sink"], [3])
        run["ledger"]["acknowledged"].pop()
        with self.assertRaises(ValueError):
            account("normal", run)

    def test_refused_input_may_stay_missing_but_reopen_is_required(self):
        run = evidence("normal")
        for name in ("accepted", "queued", "acknowledged"):
            run["ledger"][name].remove(4)
        run["received"].remove(receipt(4))
        result = account("normal", run)
        self.assertEqual(result["missing_at_sink"], [3, 4])
        self.assertEqual(result["accepted_after_refusal"], [])
        run["ledger"]["reopened"] = False
        with self.assertRaises(ValueError):
            account("normal", run)

    def test_early_reopen_or_no_work_held_cannot_prove_overflow(self):
        for changed in (
            {"reopened": True},
            {"deferred": []},
            {"drained": [9]},
            {"accepted": [1, 2, 3]},
        ):
            run = evidence("normal")
            run["before"].update(changed)
            with self.assertRaises(ValueError):
                account("normal", run)
        run = evidence("normal")
        run["ledger"]["drained"] = []
        with self.assertRaises(ValueError):
            account("normal", run)

    def test_interrupt_during_next_preflight_ends_the_suite(self):
        original = signal.getsignal(signal.SIGINT)

        def simulate(report, *_):
            if report["phase"] == "missing_route":
                signal.raise_signal(signal.SIGINT)
            with check_routing.handling_interrupts(lambda *_: None):
                report.update(head="a", images={}, edgeHub={}, edgeAgent={})

        with (
            patch.object(check_routing, "execute", side_effect=simulate) as execute,
            patch.object(sys, "stdout", io.StringIO()) as output,
        ):
            self.assertEqual(check_routing.main(), 130)
            self.assertEqual(execute.call_count, 2)
            self.assertEqual(json.loads(output.getvalue())["status"], "interrupted")
        self.assertIs(signal.getsignal(signal.SIGINT), original)

    def test_cancel_during_start_prevents_the_next_engine_command(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(sig=sig):
                report = {"phase": "normal", "images": {"acceptance": {"id": "candidate"}}}
                lab = RoutingLab(Path(tmp), report)
                lab.containers["upstream"] = "peer"

                def cancelled_start(*args, sig=sig, **kwargs):
                    signal.raise_signal(sig)
                    return "filter-id"

                with (
                    check_routing.handling_interrupts(lab.cancel),
                    patch("check_acceptance.podman", side_effect=cancelled_start),
                    patch.object(
                        check_routing,
                        "podman",
                        side_effect=AssertionError(
                            "check for cancellation after container startup before launching a probe"
                        ),
                    ) as commands,
                ):
                    with self.assertRaises(InterruptedError):
                        lab.probes()
                    self.assertEqual(lab.containers["filter"], "filter-id")
                    commands.assert_not_called()

    def test_preflight_cancellation_survives_a_real_captured_subprocess_wait(self):
        # The selector used by subprocess.run can retry InterruptedError internally.
        child = """import os, sys, time
time.sleep(0.08)
os.kill(int(sys.argv[1]), int(sys.argv[2]))
time.sleep(0.05)
"""
        for sig in (signal.SIGINT, signal.SIGTERM):

            def preflight(report, *_, sig=sig):
                if report["phase"] == "missing_route":
                    check_acceptance.run(
                        sys.executable, "-I", "-c", child, str(os.getpid()), str(int(sig))
                    )
                report.update(head="a", images={}, edgeHub={}, edgeAgent={})

            with (
                self.subTest(sig=sig),
                patch.object(check_routing, "execute", side_effect=preflight) as execute,
                patch.object(sys, "stdout", io.StringIO()) as output,
            ):
                status = check_routing.main()
                self.assertEqual(
                    status,
                    130,
                    "propagate cancellation outside the selector's InterruptedError retry path",
                )
                self.assertEqual(execute.call_count, 2)
                self.assertEqual(json.loads(output.getvalue())["status"], "interrupted")
