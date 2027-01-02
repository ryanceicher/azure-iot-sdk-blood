"""Measure blocked workload operations and enforce a process-level stop budget."""

import argparse
import json
import re
import signal
import subprocess
import sys
import threading
import time

import blood_toolchain as tool
from edge_peer import Workload, require
from method_peer import gateway
from verify_edge import SOURCE, output, route, timed_laboratory

APP = tool.executable(tool.ROOT / "dist/exercise")
FILTER = tool.executable(tool.ROOT / "dist/filter")


class Delayed(Workload):
    def do_GET(self):
        self.server.trust_starts.append(time.monotonic())
        super().do_GET()

    def do_POST(self):
        self.server.sign_starts.append(time.monotonic())
        super().do_POST()

    def reply(self, obj, status):
        peer = self.server
        if peer.target in obj and not peer.entered.is_set():
            peer.entered.set()
            if peer.hold:
                # Do not send a byte. Observe the client's own timeout or the
                # supervisor terminating the process, with an outer safety cap.
                self.connection.settimeout(70)
                try:
                    require(not self.connection.recv(1), "unexpected request data")
                except ConnectionResetError:
                    # TerminateProcess can reset a Windows loopback connection.
                    if not tool.WINDOWS:
                        raise
                peer.closed.set()
                return
            time.sleep(1.4)
        super().reply(obj, status)


def timing(child, timeout):
    out, err = child.communicate(timeout=timeout)
    require(child.returncode == 0 and not out, "measurement failed")
    match = re.fullmatch(rb"open (\d+)(?: poll (\d+) close (\d+))?\n", err)
    require(match, "missing timing output")
    return {
        name: int(value)
        for name, value in zip(("open_ms", "poll_ms", "close_ms"), match.groups(), strict=True)
        if value
    }


def recover(lab, mode, result):
    with (
        gateway(lab) as server,
        lab.run(APP, "delay-" + mode, str(server.server_port)) as child,
    ):
        stall = lab.workload
        require(stall.entered.wait(5), "no workload request")
        require(child.poll() is None, "owner stopped before the delay")
        started = time.monotonic()
        if mode.startswith("stop-"):
            # Only our disposable test child. No owner-thread close is possible
            # while it is inside the synchronous C SDK.
            child.terminate()
            stopped = 1 if tool.WINDOWS else -signal.SIGTERM
            require(child.wait(timeout=2) == stopped, "failed to contain stalled owner")
            result["stop_ms"] = round(1000 * (time.monotonic() - started), 2)
            require(stall.closed.wait(2), "blocked socket remained open")
            route(lab, FILTER)
        elif mode == "trust-timeout":
            result.update(timing(child, 72))
            require(59000 <= result["open_ms"] < 70000, "unexpected trust timeout")
            require(stall.closed.wait(2) and not stall.sign_requests, "unexpected MQTT startup")
            route(lab, FILTER)
        else:
            with lab.accept(timeout=74 if stall.hold else 10) as peer:
                peer.ready()
                if mode == "invoke":
                    # Input releases the recovery operation. The expired call
                    # must not have reached signing or the HTTPS gateway.
                    require(stall.sign_requests == 1 and not server.attempts, "expired work")
                    require(
                        len(stall.trust_starts) <= 2
                        and max(stall.trust_starts) < stall.sign_starts[0],
                        "expired call started new workload traffic",
                    )
                    result["pre_expiry_trust_requests"] = len(stall.trust_starts) - 1
                peer.input(b"resume", SOURCE)
                peer.ack(output(peer, b"resume", {}))
                require(peer.acks == [7], "missing input acknowledgment")
                result.update(timing(child, 8))
            measured = result["open_ms" if mode == "trust" else "poll_ms"]
            if stall.hold:
                require(59000 <= measured < 70000 and stall.closed.is_set(), "wrong sign timeout")
            else:
                require(1300 <= measured < 8000, "workload did not block the expected operation")
            require(result["close_ms"] < 2000, "close stalled after recovery")
        if mode == "invoke":
            require(
                server.seen == {"read"} and server.attempts == server.requests == 1,
                "expected only the fresh recovery call",
            )
            result.update(expired="timed-out", recovery_http=200, recovery_method=404)
        else:
            require(not server.attempts, "unexpected HTTPS traffic")


def measure(mode, result):
    with timed_laboratory(82 if mode.endswith("-timeout") else 20) as lab:
        peer = lab.workload
        peer.RequestHandlerClass = Delayed
        peer.target = "certificate" if "trust" in mode else "digest"
        peer.entered = threading.Event()
        peer.closed = threading.Event()
        peer.hold = mode.startswith("stop-") or mode.endswith("-timeout")
        peer.sign_starts = []
        peer.trust_starts = []
        if mode == "sign":
            peer.fail_first_signs = 3
        try:
            recover(lab, mode, result)
        finally:
            result.update(
                trust_requests=peer.trust_requests,
                sign_requests=peer.sign_requests,
                mqtt_sessions=len(lab.sessions),
            )
        require(len(lab.sessions) == 1, "recovery session count")
        if mode == "sign":
            require(peer.sign_requests == 4, "unexpected retry count")
            intervals = [
                b - a for a, b in zip(peer.sign_starts, peer.sign_starts[1:], strict=False)
            ]
            result["min_sign_interval_ms"] = round(min(intervals) * 1000, 2)
            require(min(intervals) >= 0.085, "unpaced signing attempts")
        if mode == "invoke":
            require(
                peer.sign_requests == 2
                and peer.trust_requests == result["pre_expiry_trust_requests"] + 2,
                "unexpected work after deadline",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--timeouts", action="store_true", help="also wait through both real native timeouts"
    )
    args = parser.parse_args()
    cases = ["trust", "sign", "invoke", "stop-trust", "stop-sign"]
    if args.timeouts:
        cases += ["trust-timeout", "sign-timeout"]
    evidence = {}
    try:
        for mode in cases:
            result = evidence[mode] = {"status": "failed"}
            measure(mode, result)
            result["status"] = "passed"
    except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError):
        return 1
    finally:
        print(json.dumps(evidence, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
