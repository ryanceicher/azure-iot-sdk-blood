"""Exercise real Blood binaries against local, disposable Edge protocol fixtures."""

import argparse
import json
import os
import platform
import select
import signal
import ssl
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl

import blood_toolchain as tool
import native
from edge_peer import (
    DESIRED,
    GET,
    HOST,
    INPUTS,
    REPORT,
    TELEMETRY,
    TWIN_RES,
    certificate,
    laboratory,
    require,
    take,
)
from method_peer import boundary_string, gateway

ROOT = Path(__file__).resolve().parents[1]
BODY = bytes(range(256))
SOURCE = {"$.cdid": "device", "$.cmid": "source"}
PROPERTIES = {
    "$.mid": "message-42",
    "$.cid": "a/42 &+",
    "$.ce": "binary",
    "$.ct": "application/octet-stream",
    "tag": "v =%x",
    "other key": "one + two",
}


def finish(child, code=0, expected=b"", timeout=6):
    out, err = child.communicate(timeout=timeout)
    require(child.returncode == code, f"module exited {child.returncode}, expected {code}")
    require(not out and err == expected, "unexpected module diagnostics")


def configuration(lab, app):
    invalid = [
        ("IOTEDGE_MODULEID", None, "MissingEnvironment"),
        ("IOTEDGE_MODULEID", "a/b", "InvalidEnvironment"),
        ("IOTEDGE_AUTHSCHEME", "unsupported", "InvalidEnvironment"),
        ("IOTEDGE_WORKLOADURI", "http://invalid", "InvalidEnvironment"),
        ("IOTEDGE_WORKLOADURI", "unix://relative.sock", "InvalidEnvironment"),
        ("IOTEDGE_WORKLOADURI", lab.env["IOTEDGE_WORKLOADURI"] + "\n", "InvalidEnvironment"),
        ("IOTEDGE_DEVICEID", "", "InvalidEnvironment"),
        ("EdgeHubConnectionString", "unused", "AmbiguousCredentials"),
        ("IotHubConnectionString", "unused", "AmbiguousCredentials"),
    ]
    if tool.WINDOWS:
        invalid.extend(
            [
                ("IOTEDGE_GATEWAYHOSTNAME", "gateway.example.invalid", "InvalidEnvironment"),
                ("IOTEDGE_WORKLOADURI", "unix:///tmp/edge.sock", "InvalidEnvironment"),
                ("IOTEDGE_WORKLOADURI", "http://127.0.0.1:0", "InvalidEnvironment"),
                ("IOTEDGE_WORKLOADURI", "http://127.0.0.1:80@other.invalid", "InvalidEnvironment"),
            ]
        )
    else:
        invalid.append(("IOTEDGE_WORKLOADURI", "http://127.0.0.1:50001", "InvalidEnvironment"))
    for name, value, error in invalid:
        env = lab.env.copy()
        if value is None:
            del env[name]
        else:
            env[name] = value
        expected = f"Open failed: Error.{error}"
        if error != "AmbiguousCredentials":
            expected += " { variable: " + name + " }"
        with lab.run(app, env=env) as child:
            finish(child, 1, (expected + "\n").encode())
    require(lab.workload.trust_requests == 0, "bad environment reached the workload")
    lab.workload.trust_status = 500
    with lab.run(app) as child:
        finish(child, 1, b"Open failed: Error.WorkloadUnavailable\n")
    require(
        lab.workload.trust_requests == 1 and not lab.workload.signatures, "trust failure ignored"
    )


def offline(lab, app):
    with lab.run(app, "offline") as child:
        finish(child)
    require(lab.workload.trust_requests == 2, "expected two independent trust requests")
    require(not lab.workload.signatures, "offline queueing unexpectedly started MQTT")


def bad_tls(lab, app, wrong_name):
    if wrong_name:
        lab.tls, lab.workload.certificate = certificate(lab.folder, "127.0.0.2")
    else:
        _, lab.workload.certificate = certificate(lab.folder, HOST)
    with lab.run(app, "tls") as child:
        try:
            with lab.accept():
                raise ValueError("invalid TLS peer was accepted")
        except ssl.SSLError as exc:
            # The pinned client can close immediately instead of sending a TLS alert.
            require(
                isinstance(exc, ssl.SSLZeroReturnError)
                or getattr(exc, "reason", None)
                in {
                    "UNEXPECTED_EOF_WHILE_READING",
                    "TLSV1_ALERT_UNKNOWN_CA",
                    "SSLV3_ALERT_BAD_CERTIFICATE",
                },
                "unexpected TLS error",
            )
        finish(child)
    require(not lab.sessions and lab.workload.trust_requests == 1, "expected failed TLS handshake")


def bad_signer(lab, app):
    lab.workload.sign_status = 500
    with lab.run(app, "sign-failed") as child:
        finish(child, timeout=8)
    require(1 <= lab.workload.sign_requests <= 46, "missing or unpaced sign requests")
    lab.listener.settimeout(0.1)
    try:
        conn, _ = lab.listener.accept()
    except TimeoutError:
        return
    conn.close()
    raise ValueError("sign failure was followed by a connection attempt")


def signer_recovery(lab, app):
    lab.workload.fail_first_signs = 3
    route(lab, app)
    require(lab.workload.sign_requests == 4, "did not recover from signing failures")


def refused(lab, app):
    with lab.run(app, "refused") as child, lab.accept() as peer:
        peer.connack(5)
        finish(child)


def output(peer, body=BODY, props=None, *, duplicate=False):
    topic, payload, mid = peer.publication()
    require(topic.startswith(TELEMETRY), "unexpected telemetry topic")
    require(payload == body, "binary payload changed")
    fields = parse_qsl(topic.removeprefix(TELEMETRY), keep_blank_values=True, strict_parsing=True)
    expected = {**PROPERTIES, "$.on": "output1"} if props is None else props
    require(len(fields) == len(expected) and dict(fields) == expected, "telemetry metadata changed")
    require(mid != 0, "expected QoS 1 telemetry")
    require(peer.stats["publications"][-1]["dup"] == duplicate, "unexpected MQTT DUP flag")
    return mid


def route(lab, app, *, lost=False):
    args = ["lost"] if lost else []
    with lab.run(app, *args) as child, lab.accept() as peer:
        peer.ready()
        peer.input(BODY, {**SOURCE, **PROPERTIES})
        mid = output(peer)
        require(peer.acks == [7], "missing or repeated input acknowledgement")
        if lost:
            # The consumer checks that capacity stays reserved and close returns ID 1.
            peer.ack(mid % 65535 + 1)
            finish(child)
        else:
            # No successful exit until the matching PUBACK.
            try:
                child.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise ValueError("consumer finished before peer acknowledgement")
            peer.ack(mid)
            finish(child, expected=b"Peer acknowledged output1\n")


def stall(lab, app):
    with lab.run(app, "stall") as child, lab.accept():
        # Deliberately withhold CONNACK. An accepted send remains unresolved.
        finish(child)


def no_retry(lab, app):
    with lab.run(app, "no-retry") as child, lab.accept():
        # Wait through a short CONNACK timeout and observe RetryExpired.
        finish(child, timeout=10)


def retransmission(peer, mid, body=b"\x00*\xff"):
    peer.sock.settimeout(75)
    resent = output(peer, body, {}, duplicate=True)
    require(resent == mid, "retransmission changed packet ID")


def send_timeout(lab, app):
    with lab.run(app, "timeout") as child, lab.accept() as peer:
        peer.connack()
        retransmission(peer, output(peer, b"\x00*\xff", {}))
        require(not peer.subscriptions, "send-only client subscribed")
        finish(child, timeout=80)


def interrupted_subscribe(lab, expected, second):
    # Let the later send expire while the replacement SUBACK is outstanding.
    # The next CONNACK retains a session without confirmed subscriptions.
    with lab.accept(timeout=12) as partial:
        partial.connack()
        op, data = partial.packet()
        require(op == 130, "missing replacement SUBSCRIBE")
        partial.subscribe(data, acknowledge=False)
        require(partial.subscriptions == expected, "incomplete replacement filters")
        partial.sock.settimeout(15)
        try:
            while True:
                item = partial.receive()
                if item is not None:
                    require(
                        item == (TELEMETRY, b"later", second)
                        and partial.stats["publications"][-1]["dup"],
                        "unexpected work before the second timeout",
                    )
        except (EOFError, ConnectionResetError):
            pass


def subscription_recovery(lab, app, mode):
    drop = mode == "subscription-reconnect"
    resumed = mode == "timeout-resumed"
    interrupted = mode == "timeout-interrupted"
    expected = {INPUTS, TWIN_RES + "#", DESIRED + "#"}
    if not drop:
        expected.add(METHODS + "#")
    with lab.run(app, mode) as child:
        with lab.accept() as peer:
            peer.connack()
            twin_request(peer, GET, 200, b'{"desired":{"$version":1}}')
            first = output(peer, b"\x00*\xff", {})
            require(peer.subscriptions == expected, "incorrect original filters")
            if drop:
                peer.ack(first)
                # Fence the ordinary drop after the ACK using an ordered input.
                peer.input(b"drop", SOURCE, mid=6)
                while not peer.acks:
                    require(peer.receive() is None, "unexpected send before drop")
                require(peer.acks == [6], "control input not acknowledged")
            else:
                if interrupted:
                    peer.sock.settimeout(12)
                    second = output(peer, b"later", {})
                    require(second != first, "duplicate send identifier")
                retransmission(peer, first)
                if interrupted:
                    retransmission(peer, second, b"later")
                # Wait for the client's real timeout before closing this socket.
                try:
                    while True:
                        require(peer.receive() is None, "unexpected send before timeout")
                except (EOFError, ConnectionResetError):
                    pass
            require(peer.stats["subscription_filters"] == len(expected), "repeated initial filter")
        if interrupted:
            interrupted_subscribe(lab, expected, second)
        with lab.accept(timeout=12) as fresh:
            if resumed:
                fresh.subscriptions.update(expected)
            fresh.connack(resumed=resumed or interrupted)
            sent = read = False
            while not (sent and read):
                topic, body, mid = fresh.publication()
                if topic == TELEMETRY:
                    require(not sent and body == b"recovered" and mid, "bad new telemetry")
                    fresh.ack(mid)
                    sent = True
                else:
                    path, rid = topic.split("?$rid=")
                    require(
                        path == GET and rid.isdecimal() and not body and not read, "bad twin read"
                    )
                    require(TWIN_RES + "#" in fresh.subscriptions, "missing twin replies")
                    if mid:
                        fresh.ack(mid)
                    fresh.publish(TWIN_RES + "200/?$rid=" + rid, b'{"desired":{"$version":2}}')
                    read = True
            require(fresh.subscriptions == expected, "incorrect recovered filters")
            fresh.input(BODY, SOURCE)
            fresh.publish(DESIRED + "?$version=3", b'{"$version":3}')
            if not drop:
                call(fresh, "ping", "recovered")
                reply(fresh, "recovered", 200, b"null")
            fresh.ack(output(fresh, BODY, {}))
            require(fresh.acks == [7], "missing or duplicate recovered input ACK")
            require(
                fresh.stats["subscription_filters"] == (0 if resumed else len(expected)),
                "unnecessary subscription",
            )
            finish(child)


def overflow(lab, app):
    with lab.run(app, "overflow") as child, lab.accept() as peer:
        peer.ready()
        output(peer, b"*", {})  # Deliberately keep the pending budget full.
        peer.input(BODY, SOURCE)
        try:
            while True:
                require(peer.receive() is None, "input beyond limit was forwarded")
        except (EOFError, ConnectionResetError):
            pass
        finish(child)
        require(not peer.acks, "acknowledged a refused input")


def input_boundaries(lab, app):
    with lab.run(app, "input-boundaries") as child:
        for version in (1, 2):
            with lab.accept() as peer:
                peer.connack()
                snapshot = json.dumps({"desired": {"$version": version}}).encode()
                twin_request(peer, GET, 200, snapshot)
                if version == 1:
                    while DESIRED + "#" not in peer.subscriptions:
                        require(peer.receive() is None, "unexpected twin request")
                    for i in range(3):
                        data = json.dumps({"$version": i + 2}).encode().ljust(131071 + i)
                        peer.publish(DESIRED + "?$version=" + str(i + 2), data)
                try:
                    while True:
                        require(peer.receive() is None, "unexpected publication on twin close")
                except (EOFError, ConnectionResetError):
                    pass
        for row in range(3):
            with lab.accept() as peer:
                peer.ready()
                for i in range(3):
                    props = dict(SOURCE)
                    if row == 1:
                        # Seven NULs, three six-byte fields and one key/value pair.
                        props["k"] = "%" * (16355 + i)
                    if row == 2:
                        props.update({f"k{j}": "v" for j in range(63 + i)})
                    peer.input(b"*" * (262143 + i if row == 0 else 1), props, mid=i + 1)
                    if i < 2:
                        while len(peer.acks) <= i:
                            require(peer.receive() is None, "unexpected input response")
                try:
                    while True:
                        require(peer.receive() is None, "forwarded over-budget input")
                except (EOFError, ConnectionResetError):
                    pass
                require(peer.acks == [1, 2], "wrong input admission or overflow settlement")
        with lab.accept() as peer:
            peer.ready()
            peer.input(b"*", {**SOURCE, "empty": ""})
            peer.ack(output(peer, b"*", {}))
            require(peer.acks == [7], "reopen failed")
            finish(child)


def boundaries(lab, app):
    with (
        gateway(lab) as server,
        lab.run(app, "boundaries", str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        peer.connack()
        twin_request(peer, GET, 200, b'{"desired":{"$version":1}}')
        for size in (262138, 262139):
            peer.ack(output(peer, b"*" * size, {}))
        for size in (16375, 16376):
            topic, body, mid = peer.publication()
            require(topic == TELEMETRY + "v=" + "%25" * size and not body, "wrong escaped topic")
            peer.ack(mid)
        for count in (63, 64):
            peer.ack(output(peer, b"", {f"k{i}": "" for i in range(count)}))
        for size in (127, 128):
            peer.ack(output(peer, b"", {"$.on": "n" * size}))
        peer.ack(output(peer, b"", {}))
        for size in (131071, 131072):
            twin_request(peer, REPORT, 204, b"", b'{"v":' + boundary_string(size - 6) + b"}")
        twin_request(peer, REPORT, 204, b"", b"{}")
        for version, size in enumerate((131071, 131072, 131073, 0), 2):
            data = json.dumps({"desired": {"$version": version}}).encode()
            twin_request(peer, GET, 200, data.ljust(size))
        # The client publishes only after the last HTTPS result has drained.
        for size in (245759, 245760):
            peer.ack(output(peer, b"*" * size, {"v": "%" * 16376}))
        peer.ack(output(peer, b"*", {}))
        require(server.requests == 8, "wrong number of accepted method calls")
        for size in (127, 128):
            payload = boundary_string(131071 + size - 127)
            call(peer, "r" * size, size, payload)
            reply(peer, size, 200, payload)
        for name, payload, status in [
            ("r" * 129, b"null", 400),
            ("bad", boundary_string(131073), 413),
            ("bad", b"", 400),
        ]:
            call(peer, name, status, payload)
            reply(peer, status, status)
        call(peer, "recover", 7, b"null")
        reply(peer, 7, 200, b"null")
        finish(child)


def multi(lab, app):
    with lab.run(app, "multi") as child, lab.accept() as peer:
        peer.ready()
        peer.input(BODY, {**SOURCE, **PROPERTIES})
        first = output(peer)
        peer.input(b"", {**SOURCE, "empty": ""}, name="other", mid=8)
        second = output(peer, b"", {"empty": ""})
        require(first != second and peer.acks == [7, 8], "bad input/output IDs")
        peer.ack(second)
        peer.ack(first)
        finish(child)


def restart(lab, app):
    with lab.run(app, "restart") as child:
        with lab.accept() as peer:
            peer.ready()
            peer.input(BODY, {**SOURCE, **PROPERTIES})
            initial = output(peer)
            require(peer.acks == [7], "input not acknowledged before disconnect")
        # Drop the first connection after PUBLISH but before PUBACK.
        with lab.accept(timeout=12) as peer:
            peer.sock.settimeout(75)
            peer.ready()
            mid = output(peer, duplicate=True)
            require(mid == initial, "reconnect changed the in-flight packet ID")
            peer.ack(mid)
            peer.input(b"", SOURCE, name="other", mid=8)
            peer.ack(output(peer, b"", {"empty": ""}))
            require(peer.acks == [8], "subscription did not recover")
            finish(child)


def twin_request(peer, prefix, status, payload, expected=b""):
    topic, body, mid = peer.publication()
    require(topic.startswith(prefix + "?$rid=") and body == expected, "wrong twin request")
    require(TWIN_RES + "#" in peer.subscriptions, "twin response subscription missing")
    if mid:
        peer.ack(mid)
    rid = topic.split("?$rid=", 1)[1]
    require(rid.isdecimal(), "invalid twin request identifier")
    peer.publish(TWIN_RES + str(status) + "/?$rid=" + rid, payload)


def pending_twin(peer, expected):
    topic, data, mid = peer.publication()
    path, rid = topic.split("?$rid=")
    require(
        path in expected and data == expected[path] and rid.isdecimal(), "wrong pending request"
    )
    require(TWIN_RES + "#" in peer.subscriptions, "response filter missing")
    if mid:
        peer.ack(mid)
    return path, rid


def twin_reply(peer, rid, status, body):
    peer.publish(TWIN_RES + str(status) + "/?$rid=" + rid, body)


def recovered_twin(peer, old):
    _, rid = pending_twin(peer, {GET: b""})
    require(rid not in old, "reused twin request identifier")
    # A late response for an already completed operation must neither release
    # this reservation nor advance the desired version to 99.
    for stale in old:
        twin_reply(peer, stale, 200, b'{"desired":{"$version":99}}')
    twin_reply(peer, rid, 200, b'{"desired":{"$version":11}}')
    peer.publish(DESIRED + "?$version=12", b'{"$version":12}')
    twin_request(peer, REPORT, 204, b"", b'{"ok":true}')


def interrupted_twin(lab, app, mode):
    read = "-get-" in mode
    resumed = mode.endswith("-resumed")
    with lab.run(app, mode) as child:
        with lab.accept() as first:
            first.connack()
            twin_request(first, GET, 200, b'{"desired":{"$version":10}}')
            _, old = pending_twin(first, {GET: b""} if read else {REPORT: b"{}"})
        if mode.endswith("-close"):
            finish(child)
            return
        with lab.accept(timeout=12) as peer:
            if resumed:
                peer.subscriptions.update(first.subscriptions)
            peer.connack(resumed=resumed)
            _, automatic = pending_twin(peer, {GET: b""})
            require(old != automatic and DESIRED + "#" in peer.subscriptions, "bad reconnect")
            peer.publish(DESIRED + "?$version=11", b'{"$version":11}')
            twin_reply(peer, automatic, 200, b'{"desired":{"$version":10}}')
            if read:
                if resumed:
                    twin_reply(peer, old, 200, b'{"desired":{"$version":9}}')
                else:
                    twin_reply(peer, old, 500, b"{}")
            else:
                twin_reply(peer, old, 204 if resumed else 400, b"")
            recovered_twin(peer, [old, automatic])
            finish(child)


def twin_deadlines(lab, app):
    with lab.run(app, "twin-deadlines") as child, lab.accept() as peer:
        peer.connack()
        twin_request(peer, GET, 200, b'{"desired":{"$version":10}}')
        requests = {}
        expected = {GET: b"", REPORT: b"{}"}
        for _ in range(2):
            path, rid = pending_twin(peer, expected)
            require(path not in requests and rid not in requests.values(), "duplicate request")
            requests[path] = rid
        # Handle keepalives, but withhold both responses. The owner checks
        # its ledger at each deadline before it submits any recovery work.
        peer.sock.settimeout(325)
        recovered_twin(peer, requests.values())
        finish(child)


def on_demand(lab, app):
    with lab.run(app, "on-demand") as child, lab.accept() as peer:
        peer.connack()
        report = None
        reads = set()
        # The pinned C transport adds its own GET when subscribing for replies.
        while not report or len(reads) < 2 or DESIRED + "#" not in peer.subscriptions:
            publication = peer.receive()
            if not publication:
                continue
            topic, body, mid = publication
            if mid:
                peer.ack(mid)
            path, rid = topic.split("?$rid=")
            require(rid.isdecimal() and TWIN_RES + "#" in peer.subscriptions, "invalid request")
            if path == REPORT:
                require(not report and body == b'{"ready":true}', "unexpected reported patch")
                report = rid
            else:
                require(path == GET and not body and rid not in reads, "unexpected twin read")
                reads.add(rid)
                peer.publish(TWIN_RES + "200/?$rid=" + rid, b'{"desired":{"$version":17}}')
        require(INPUTS not in peer.subscriptions and report not in reads, "wrong twin session")
        # Insert a desired patch before the report result. With the watcher off,
        # the application must see only its own two correlated operations.
        peer.publish(DESIRED + "?$version=18", b'{"$version":18}')
        peer.publish(TWIN_RES + "204/?$rid=" + report, b"")
        finish(child)


def twins(lab, app):
    with lab.run(app, "twins") as child, lab.accept() as peer:
        peer.connack()
        twin_request(peer, GET, 200, b'{"desired":{"$version":1},"reported":{}}')
        while DESIRED + "#" not in peer.subscriptions:
            require(peer.receive() is None, "unexpected twin request")
        require(INPUTS not in peer.subscriptions, "send-only session subscribed to inputs")
        for index, version in enumerate([2, 2, 4]):
            payload = json.dumps({"threshold": 42, "$version": version}).encode()
            peer.publish(DESIRED + "?$version=" + str(version), payload)
            if index == 0:
                twin_request(peer, REPORT, 204, b"", b'{"ready":true}')
        twin_request(peer, GET, 200, b'{"desired":{"$version":4},"reported":{}}')
        twin_request(peer, REPORT, 400, b"{}", b'{"ready":false}')
        twin_request(peer, GET, 500, b'{"error":"unavailable"}')
        finish(child)


def worker(lab, app, mode):
    with lab.run(app) as child, lab.accept() as peer:

        def expect(lines):
            # Synchronize with the application before releasing the PUBACK.
            # Input PUBACK alone does not prove the event reached the owner.
            received = b""
            while len(received) < len(lines):
                # WinSock select only accepts sockets. The case watchdog
                # terminates the child and closes the pipe on a stall.
                if not tool.WINDOWS:
                    require(select.select([child.stderr], [], [], 4)[0], "worker stalled")
                chunk = os.read(child.stderr.fileno(), 4096)
                require(chunk, "worker stopped early")
                received += chunk
            require(received == lines, "unexpected worker transition")

        def patch(version, threshold):
            body = json.dumps({"$version": version, "threshold": threshold}).encode()
            peer.publish(DESIRED + "?$version=" + str(version), body)

        peer.connack()
        twin_request(peer, GET, 200, b'{"desired":{"$version":1,"threshold":10}}')
        if mode == "fair":
            topic, data, mid = peer.publication()
            require(
                topic.startswith(REPORT + "?$rid=") and data == b'{"threshold":10}', "bad report"
            )
            if mid:
                peer.ack(mid)
            peer.input(b"A", SOURCE)
            patch(2, 20)
            expect(b"Applied 10\nDeferred input\nApplied 20\n")
            peer.publish(TWIN_RES + "204/?$rid=" + topic.split("?$rid=")[1], b"")
            mid = output(peer, b"A", {"$.on": "output1"})
            peer.input(b"B", SOURCE, mid=8)
            patch(3, 30)
            expect(b"Report 1 confirmed\nDeferred input\nApplied 30\n")
            peer.ack(mid)
            twin_request(peer, REPORT, 204, b"", b'{"threshold":30}')
            peer.ack(output(peer, b"B", {"$.on": "output1"}))
            peer.input(b"stop", SOURCE, name="stop", mid=9)
            finish(
                child,
                expected=b"Send 2 acknowledged\nReport 3 confirmed\n"
                b"Send 4 acknowledged\nDraining\nDrained\n",
            )
            return
        twin_request(peer, REPORT, 204, b"", b'{"threshold":10}')
        require({DESIRED + "#", INPUTS} <= peer.subscriptions, "missing worker subscriptions")
        if mode in ("unread", "unconfirmed"):
            peer.input(b"A", SOURCE)
            mid = output(peer, b"A", {"$.on": "output1"})
            with peer.together():
                peer.input(b"B", SOURCE, mid=8)
                peer.input(b"stop", SOURCE, name="stop", mid=9)
                peer.publish(DESIRED + "?$version=2", b"{}")
                if mode == "unread":
                    peer.ack(mid)
            terminal = (
                b"Send 2 acknowledged\nStopped early, unread 1\n"
                if mode == "unread"
                else b"Unconfirmed 2\nStopped early, unread 0\n"
            )
            out, err = child.communicate(timeout=5)
            require(
                child.returncode == 2
                and not out
                and err
                == b"Applied 10\nReport 1 confirmed\nDeferred input\nDropped deferred input\n"
                b"Draining\nUnsolicited twin failed\n"
                + terminal,
                "report every operation ID and outcome from poll and close, including unread results",
            )
            return
        patch(2, 20)
        twin_request(peer, REPORT, 204, b"", b'{"threshold":20}')
        patch(2, 1)
        patch(3, 256)
        peer.input(bytes([15]), SOURCE, mid=7)  # Below the last valid threshold.
        peer.input(bytes([30]), SOURCE, mid=8)
        props = {"$.on": "output1"}
        mid = output(peer, bytes([30]), props)
        peer.input(bytes([31]), SOURCE, mid=9)
        expect(
            b"Applied 10\nReport 1 confirmed\nApplied 20\nReport 2 confirmed\n"
            b"Ignored stale update\nNo valid threshold\nDeferred input\n"
        )
        peer.ack(mid)
        peer.ack(output(peer, bytes([31]), props))
        patch(5, 1)
        if mode == "stale-read":
            twin_request(peer, GET, 200, b'{"desired":{"$version":4,"threshold":1}}')
            finish(
                child,
                2,
                b"Send 3 acknowledged\nSend 4 acknowledged\nRequested snapshot\n"
                b"Read 5 stale\nStopped early, unread 0\n",
            )
            return
        if mode == "read-error":
            twin_request(peer, GET, 500, b"{}")
            finish(
                child,
                2,
                b"Send 3 acknowledged\nSend 4 acknowledged\nRequested snapshot\n"
                b"Read 5 failed\nStopped early, unread 0\n",
            )
            return
        twin_request(peer, GET, 200, b'{"desired":{"$version":5,"threshold":40}}')
        twin_request(peer, REPORT, 204, b"", b'{"threshold":40}')
        peer.input(bytes([32]), SOURCE, mid=10)
        peer.input(bytes([50]), SOURCE, mid=11)
        mid = output(peer, bytes([50]), props)
        started = time.monotonic()
        peer.input(b"stop", SOURCE, name="stop", mid=12)
        expect(
            b"Send 3 acknowledged\nSend 4 acknowledged\nRequested snapshot\n"
            b"Read 5 completed\nApplied 40\nReport 6 confirmed\nDraining\n"
        )
        while len(peer.acks) < 6:
            require(peer.receive() is None, "submitted after stop")
        require(peer.acks == list(range(7, 13)), "wrong worker input acknowledgments")
        if mode == "force":
            finish(child, 2, b"Unconfirmed 7\nStopped early, unread 0\n", timeout=4)
            require(time.monotonic() - started >= 0.95, "worker skipped the drain")
        else:
            peer.ack(mid)
            finish(child, expected=b"Send 7 acknowledged\nDrained\n")


METHODS = "$iothub/methods/POST/"


def method_unsubscribe(peer):
    op, data = peer.packet()
    require(op == 162 and len(data) > 2, "missing method UNSUBSCRIBE")
    topic, rest = take(data[2:])
    require(topic.decode() == METHODS + "#" and not rest, "wrong unsubscribe")
    return data[:2]


def method_session(peer):
    peer.connack()
    while METHODS + "#" not in peer.subscriptions:
        require(peer.receive() is None, "unexpected publication before method subscription")
    require(INPUTS not in peer.subscriptions, "method-only client subscribed to inputs")


def call(peer, name, rid, body=b"{}"):
    peer.publish(f"{METHODS}{name}/?$rid={rid}", body)


def reply(peer, rid, status, body=b"{}"):
    topic, payload, mid = peer.publication()
    require(topic == f"$iothub/methods/res/{status}/?$rid={rid}", "wrong method status or ID")
    require(not mid and payload == body, "wrong method QoS or payload")


def methods(lab, app):
    with lab.run(app) as child, lab.accept() as peer:
        method_session(peer)
        for i, (name, payload, status, expected) in enumerate(
            [
                ("ping", b"{}", 200, b'{"ready":true}'),
                ("double", b"42", 200, b"84"),
                ("double", b"[]", 400, b'{"error":"expected u32"}'),
                ("unknown", b"{}", 404, b'{"error":"unknown method"}'),
                ("echo", b"bad", 400, b"{}"),
                ("echo", b'"\xff"', 400, b"{}"),
                ("echo", b" " * 131073, 413, b"{}"),
                ("echo", b'"' + b"x" * 131070 + b'"', 200, None),
                ("echo", ' {"values":[null, "☀", 12345678901234567890]} '.encode(), 200, None),
            ]
        ):
            rid = f"request-{i}"
            call(peer, name, rid, payload)
            reply(peer, rid, status, payload if expected is None else expected)
        require(child.poll() is None, "method server stopped")


def method_limits(lab, app):
    with lab.run(app, "methods") as child, lab.accept() as peer:
        method_session(peer)
        call(peer, "ignore", 0, b'"' + b"x" * 1024 + b'"')
        reply(peer, 0, 429)
        call(peer, "hold", 1, b'{"order":1}')
        peer.ack(output(peer, b"*", {}))
        call(peer, "reverse", 2, b'{"order":2}')
        reply(peer, 2, 201, b'{"order":2}')
        reply(peer, 1, 200, b'{"order":1}')
        call(peer, "hold", 3)
        peer.ack(output(peer, b"*", {}))
        call(peer, "ignore", 4)
        call(peer, "ignore", 5)
        reply(peer, 5, 429)
        # Both held calls expire, in either order.
        expected = {f"$iothub/methods/res/504/?$rid={i}" for i in (3, 4)}
        for _ in range(2):
            topic, payload, mid = peer.publication()
            require(topic in expected and not mid and payload == b"{}", "missing method expiry")
            expected.remove(topic)
        call(peer, "stale", 6)
        reply(peer, 6, 204, b"null")
        call(peer, "mix", 7)
        sent = reported = False
        while not (sent and reported):
            topic, body, mid = peer.publication()
            if mid:
                peer.ack(mid)
            if topic == TELEMETRY:
                require(not sent and body == b"*" and mid, "bad concurrent telemetry")
                sent = True
            else:
                path, rid = topic.split("?$rid=")
                require(rid.isdecimal() and TWIN_RES + "#" in peer.subscriptions, "bad twin")
                if path == GET:
                    peer.publish(TWIN_RES + "200/?$rid=" + rid, b'{"desired":{"$version":1}}')
                else:
                    require(path == REPORT and body == b'{"active":true}', "bad concurrent report")
                    peer.publish(TWIN_RES + "204/?$rid=" + rid, b"")
                    reported = True
        reply(peer, 7, 200, b'{"sent":true}')
        call(peer, "quit", 8)
        finish(child)


def method_reconnect(lab, app):
    with lab.run(app, "methods") as child:
        with lab.accept() as peer:
            method_session(peer)
            call(peer, "hold", "old")
            peer.ack(output(peer, b"*", {}))
        with lab.accept(timeout=12) as peer:
            method_session(peer)
            call(peer, "stale", "old")
            reply(peer, "old", 204, b"null")
            call(peer, "quit", "end")
            finish(child)


def method_opt_out(lab, app):
    with lab.run(app, "methods") as child, lab.accept() as peer:
        method_session(peer)
        call(peer, "quit", "last")
        reply(peer, "last", 503)
        method_unsubscribe(peer)
        finish(child)
    # Even a graceful close cannot guarantee broker receipt. Restore the old
    # subscription on a fresh client with only inputs enabled.
    with lab.run(app, "multi") as child, lab.accept() as peer:
        peer.connack(resumed=True)
        while INPUTS not in peer.subscriptions:
            require(peer.receive() is None, "unexpected publish before input subscription")
        require(METHODS + "#" not in peer.subscriptions, "opted-out client subscribed")
        for rid in range(12):
            call(peer, "echo", rid)
            reply(peer, rid, 404)
        peer.input(BODY, {**SOURCE, **PROPERTIES})
        first = output(peer)
        peer.input(b"", SOURCE, name="other", mid=8)
        peer.ack(output(peer, b"", {"empty": ""}))
        peer.ack(first)
        finish(child)


def invoke(lab, app):
    with (
        gateway(lab) as server,
        lab.run(app, "invoke", str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        # Accept escaped quotes, braces inside strings and trailing whitespace.
        lab.workload.extra_fields = {"ignored": {"nested": ['"quoted" } {']}}
        lab.workload.sign_tail = lab.workload.trust_tail = b" \r\n\t"
        method_session(peer)
        call(peer, "ping", 41, b'{"while":"waiting"}')
        peer.ack(output(peer, b"*", {}))
        reply(peer, 41, 200, b'{"while":"waiting"}')
        server.release.set()
        finish(child)
        require(server.seen == {"read", "echo"}, "missing device or module invocation")


def invoke_failures(lab, app):
    with (
        gateway(lab) as server,
        lab.run(app, "invoke-failures", str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        method_session(peer)
        finish(child, timeout=10)
        require(
            server.seen
            == {
                "missing",
                "unauthorized",
                "gatewayTimeout",
                "redirect",
                "invalid",
                "oversize",
                "slow",
                "recovered",
            },
            "missing gateway failure or recovery",
        )


def invoke_refused(lab, app, fault):
    tls = fault in ("trust", "hostname")
    mode = "invoke-tls" if tls else "invoke-workload"
    with (
        gateway(lab, fault) as server,
        lab.run(app, mode, str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        if fault == "sign":
            lab.workload.sign_status = 500
        elif fault == "trust-json":
            lab.workload.trust_tail = b'\n{"extra":1}'
        elif fault == "sign-json":
            lab.workload.sign_tail = b" trailing junk"
        elif fault == "pem":
            lab.workload.certificate = "invalid trust material"
        elif fault == "digest":
            lab.workload.digest = "malformed"
        elif fault == "bundle":
            lab.workload.trust_status = 500
        elif fault == "hostname":
            lab.workload.certificate = server.pem
        method_session(peer)
        finish(child)
        if fault in ("bundle", "trust-json", "pem"):
            require(lab.workload.sign_requests == 1, "signed despite invalid workload trust")
        require(server.attempts == int(tls), "unexpected HTTPS attempts")
        require(not server.requests, "sent request across failed trust or signing")


def invoke_close(lab, app):
    with (
        gateway(lab) as server,
        lab.run(app, "invoke-close", str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        method_session(peer)
        require(server.accepted.wait(5), "no in-flight call")
        call(peer, "stop", 42)
        reply(peer, 42, 200, b"null")
        finish(child)
        require(server.seen == {"close"}, "unexpected calls during close")


def invoke_paused(lab, app):
    with (
        gateway(lab) as server,
        lab.run(app, "invoke-paused", str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        before = lab.workload.trust_requests
        method_session(peer)
        finish(child)
        require(before == lab.workload.trust_requests, "expired call contacted the workload")
        require(not server.attempts, "expired call contacted the gateway")


SCENARIOS = {
    "invoke": (invoke, "exercise"),
    "invoke-failures": (invoke_failures, "exercise"),
    "invoke-trust": (lambda lab, app: invoke_refused(lab, app, "trust"), "exercise"),
    "invoke-hostname": (lambda lab, app: invoke_refused(lab, app, "hostname"), "exercise"),
    "invoke-sign": (lambda lab, app: invoke_refused(lab, app, "sign"), "exercise"),
    "invoke-pem": (lambda lab, app: invoke_refused(lab, app, "pem"), "exercise"),
    "invoke-trust-json": (lambda lab, app: invoke_refused(lab, app, "trust-json"), "exercise"),
    "invoke-sign-json": (lambda lab, app: invoke_refused(lab, app, "sign-json"), "exercise"),
    "invoke-digest": (lambda lab, app: invoke_refused(lab, app, "digest"), "exercise"),
    "invoke-bundle": (lambda lab, app: invoke_refused(lab, app, "bundle"), "exercise"),
    "invoke-close": (invoke_close, "exercise"),
    "invoke-paused": (invoke_paused, "exercise"),
    "invoke-boundaries": (boundaries, "exercise"),
    "input-boundaries": (input_boundaries, "exercise"),
    "method-opt-out": (method_opt_out, "exercise"),
    **{
        mode: (lambda lab, app, mode=mode: subscription_recovery(lab, app, mode), "exercise")
        for mode in (
            "method-timeout",
            "subscription-reconnect",
            "timeout-resumed",
            "timeout-interrupted",
        )
    },
    "methods": (methods, "methods"),
    "method-limits": (method_limits, "exercise"),
    "method-reconnect": (method_reconnect, "exercise"),
    "environment": (configuration, "filter"),
    "offline": (offline, "exercise"),
    "trust": (lambda lab, app: bad_tls(lab, app, False), "exercise"),
    "hostname": (lambda lab, app: bad_tls(lab, app, True), "exercise"),
    "signer": (bad_signer, "exercise"),
    "signer-recovery": (signer_recovery, "filter"),
    "refused": (refused, "exercise"),
    "stalled": (stall, "exercise"),
    "no-retry": (no_retry, "exercise"),
    "lost-ack": (lambda lab, app: route(lab, app, lost=True), "exercise"),
    "overflow": (overflow, "exercise"),
    **{
        mode: (lambda lab, app, mode=mode: interrupted_twin(lab, app, mode), "exercise")
        for mode in (
            "twin-get-fresh",
            "twin-get-resumed",
            "twin-get-close",
            "twin-report-fresh",
            "twin-report-resumed",
            "twin-report-close",
        )
    },
    "multiple": (multi, "exercise"),
    "on-demand": (on_demand, "exercise"),
    "twins": (twins, "exercise"),
    **{
        "worker-" + mode: (lambda lab, app, mode=mode: worker(lab, app, mode), "worker")
        for mode in ("drain", "force", "fair", "read-error", "unread", "unconfirmed", "stale-read")
    },
    "restart": (restart, "exercise"),
    "timeout": (send_timeout, "exercise"),
    "forward": (route, "filter"),
}


SLOW = {"twin-deadlines": (twin_deadlines, "exercise")}


def deadline(signum, frame):
    raise RuntimeError("scenario exceeded its wall-clock deadline")


@contextmanager
def timed_laboratory(seconds):
    if tool.WINDOWS:
        with laboratory(deadline=time.monotonic() + seconds) as lab:
            yield lab
        return
    previous = signal.signal(signal.SIGALRM, deadline)
    try:
        signal.alarm(seconds)
        with laboratory() as lab:
            yield lab
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def source_identity(root):
    # Git searches parent directories by default. Only consult metadata at
    # the SDK root, including the .git file used by linked worktrees.
    if not (root / ".git").exists():
        return {"source": "export", "head": None, "dirty": None}

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args):
        return subprocess.check_output(["git", "--git-dir=.git", *args], cwd=root, env=env)

    top = os.fsdecode(git("rev-parse", "--show-toplevel").removesuffix(b"\n"))
    require(root.samefile(top), "Git worktree does not match the SDK root")
    return {
        "source": "git",
        "head": git("rev-parse", "--verify", "HEAD^{commit}").decode().strip(),
        "dirty": bool(git("status", "--porcelain", "--untracked-files=normal")),
    }


def verify(binaries, scenarios):
    return verify_cases(binaries, scenarios, directory=ROOT / "dist/verification")


def verify_cases(binaries, scenarios, *, directory):
    directory.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC)
    path = directory / (started.strftime("%Y%m%dT%H%M%S.%fZ") + ".json")
    print(f"Local simulation record {path}", flush=True)
    results = {}
    record = {
        "started": started.isoformat(),
        **source_identity(ROOT),
        "blood_pin": tool.pin(),
        "azure_c_pin": native.REVISION,
        "edge_reference": "1.6.8",
        "edge_runtime": None,
        "host": platform.system(),
        "architecture": platform.machine(),
        "workload_transport": "loopback HTTP" if tool.WINDOWS else "Unix socket",
        "peer_python": platform.python_version(),
        "peer_openssl": ssl.OPENSSL_VERSION,
        "fixture_sha256": tool.digest(ROOT / "tools/edge_peer.py").hex(),
        "gateway_sha256": tool.digest(ROOT / "tools/method_peer.py").hex(),
        "driver_sha256": tool.digest(Path(__file__)).hex(),
        "requested_transport": "MQTT/TLS/TCP",
        "requested_https": [case for case in scenarios if case.startswith("invoke")],
        "requested_cases": list(scenarios),
        "results": results,
    }
    for name in scenarios:
        test, program = (SCENARIOS | SLOW)[name]
        app = binaries[program]
        timeout = {
            "restart": 100,
            "twin-deadlines": 340,
            "timeout": 155,
            "method-timeout": 155,
            "timeout-resumed": 155,
            "timeout-interrupted": 165,
        }.get(name, 30)
        result = results[name] = {
            "evidence": "simulated",
            "status": "failed",
            "deadline_s": timeout,
        }
        start = time.monotonic()
        try:
            result["binary_sha256"] = tool.digest(app).hex()
            with timed_laboratory(timeout) as lab:
                try:
                    test(lab, app)
                except Exception as error:
                    # Peer parsers and child timeouts can include the input or
                    # command line. Retain only a fixed case and error type.
                    raise RuntimeError(
                        f"Local case {name} failed ({type(error).__name__})"
                    ) from None
                finally:
                    result.update(
                        trust_requests=lab.workload.trust_requests,
                        sign_requests=lab.workload.sign_requests,
                        observed_transport="MQTT/TLS/TCP" if lab.sessions else None,
                        sessions=lab.sessions,
                        https=lab.https,
                    )
            result["status"] = "passed"
        finally:
            result["elapsed_s"] = round(time.monotonic() - start, 3)
            # Save each completed or failed attempt without credentials, message
            # bodies, process output, temporary paths or exception text.
            path.write_text(json.dumps(record, indent=2) + "\n")
        print(
            f"Passed {name} ({len(lab.sessions)} MQTT sessions, {result['elapsed_s']}s)",
            flush=True,
        )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, default=tool.executable(ROOT / "dist/worker"))
    parser.add_argument("--filter", type=Path, default=tool.executable(ROOT / "dist/filter"))
    parser.add_argument("--methods", type=Path, default=tool.executable(ROOT / "dist/methods"))
    parser.add_argument("--exercise", type=Path, default=tool.executable(ROOT / "dist/exercise"))
    parser.add_argument("--case", action="append", choices=SCENARIOS | SLOW)
    args = parser.parse_args()
    verify(
        {
            "filter": args.filter,
            "exercise": args.exercise,
            "methods": args.methods,
            "worker": args.worker,
        },
        dict.fromkeys(args.case) if args.case else SCENARIOS,
    )
