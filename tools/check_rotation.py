"""Check synthetic MQTT renewal and MQTT/HTTPS trust rotation, optionally in real time."""

import argparse
import base64
import json
import signal
import ssl
import subprocess
import sys
import time

import blood_toolchain as tool
from edge_peer import DESIRED, GET, HOST, INPUTS, TWIN_RES, certificate, laboratory, require
from method_peer import gateway
from verify_edge import (
    METHODS,
    SOURCE,
    call,
    deadline,
    finish,
    method_session,
    output,
    reply,
    route,
    twin_request,
)

APP = tool.ROOT / "dist/exercise"


def session(peer, index):
    peer.connack()
    version = index * 2 - 1
    twin_request(peer, GET, 200, json.dumps({"desired": {"$version": version}}).encode())
    expected = {INPUTS, METHODS + "#", DESIRED + "#", TWIN_RES + "#"}
    while not expected <= peer.subscriptions:
        require(peer.receive() is None, "publication before subscriptions")
    require(peer.stats["subscription_filters"] == len(expected), "unexpected filters")
    peer.publish(
        DESIRED + "?$version=" + str(version + 1), json.dumps({"$version": version + 1}).encode()
    )
    body = bytes([index, 0, 255])
    peer.input(body, SOURCE)
    peer.ack(output(peer, body, {}))
    require(peer.acks == [7], "missing input acknowledgment")
    call(peer, "ping", str(index))
    reply(peer, str(index), 200)


def renew(lab, real):
    mode = "renewal" if real else "renew-control"
    with lab.run(APP, mode) as child:
        with lab.accept() as first:
            started = time.monotonic()
            session(first, 1)
            require(lab.workload.sign_requests == 1, "unexpected initial signing count")
            initial = lab.workload.signatures.copy()
            lab.workload.signatures.clear()
            # A fresh timestamp combined with the original digest must fail too.
            lab.workload.digest = base64.b64encode(
                b"renewed synthetic value".ljust(32, b".")
            ).decode()
            # Sign #1 succeeded. Fail #2 once before allowing sign #3.
            lab.workload.fail_first_signs = 2
            if real:
                first.sock.settimeout(3000)
                try:
                    while True:
                        require(first.receive() is None, "unexpected idle publication")
                except EOFError:
                    pass
                require(2875 < time.monotonic() - started < 3000, "wrong renewal boundary")
        with lab.accept(timeout=22) as fresh:
            require(lab.workload.sign_requests == 3, "missing failed sign or recovery")
            if real:
                require(initial.isdisjoint(lab.workload.signatures), "reused expiry")
            session(fresh, 2)
            fresh.input(b"finish", SOURCE, name="done", mid=8)
            finish(child)
        require(lab.workload.trust_requests == 1, "unexpected MQTT trust refresh")
    return {"sign_failures": 1, "sessions_checked": 2}


def rotate_mqtt(lab):
    # First establish that the original endpoint is usable. Replace the
    # endpoint before the next handshake, after that client obtained bundle A.
    route(lab, tool.ROOT / "dist/filter")
    lab.tls, replacement = certificate(lab.folder, HOST)

    def rotate(sock, name, context):
        lab.workload.certificate = replacement

    lab.tls.set_servername_callback(rotate)
    with lab.run(APP, "rotate-mqtt") as child:
        try:
            with lab.accept():
                raise ValueError("accepted the replacement with stale trust")
        except ssl.SSLError as exc:
            require(
                isinstance(exc, ssl.SSLZeroReturnError)
                or exc.reason
                in {
                    "UNEXPECTED_EOF_WHILE_READING",
                    "TLSV1_ALERT_UNKNOWN_CA",
                    "SSLV3_ALERT_BAD_CERTIFICATE",
                },
                "unexpected MQTT error",
            )
        require(len(lab.sessions) == 1, "unexpected MQTT session")
        with lab.accept() as peer:
            peer.ready()
            peer.input(b"reopened", SOURCE)
            peer.ack(output(peer, b"reopened", {}))
            require(peer.acks == [7], "missing input acknowledgment")
            finish(child)
    require(lab.workload.trust_requests == 3, "missing trust fetch on reopen")
    return {"untrusted_rejections": 1, "reopened": 1}


def rotate_https(lab):
    with (
        gateway(lab) as server,
        lab.run(APP, "rotate-https", str(server.server_port)) as child,
        lab.accept() as peer,
    ):
        method_session(peer)
        for step in range(3):
            if step == 1:
                server.context, replacement = certificate(lab.folder, HOST)
                server.bad_tls = True
            elif step == 2:
                lab.workload.certificate = replacement
                server.bad_tls = False
            call(peer, "rotate", str(step))
            reply(peer, str(step), 200)
            require(
                server.attempts == step + 1 and server.requests == (1, 1, 2)[step],
                "unexpected HTTPS work",
            )
        require(server.seen == {"beforeRotation", "afterRotation"}, "wrong method set")
        call(peer, "finish", "end")
        finish(child)
    require(lab.workload.trust_requests == 4, "expected one trust fetch per call and open")
    return {"untrusted_rejections": 1, "https_requests": 2}


def check(real, record):
    cases = {
        "mqtt-rotation": rotate_mqtt,
        "https-rotation": rotate_https,
        "real-renewal" if real else "reconnect-control": lambda lab: renew(lab, real),
    }
    for name, test in cases.items():
        result = record[name] = {"status": "failed"}
        started = time.monotonic()
        signal.alarm(3060 if name == "real-renewal" else 35)
        try:
            with laboratory() as lab:
                try:
                    result.update(test(lab))
                finally:
                    result.update(
                        trust_requests=lab.workload.trust_requests,
                        sign_requests=lab.workload.sign_requests,
                        mqtt_sessions=len(lab.sessions),
                    )
            result["status"] = "passed"
        finally:
            signal.alarm(0)
            result["elapsed_s"] = round(time.monotonic() - started, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--real-renewal",
        action="store_true",
        help="wait for the pinned transport to expire its own credential",
    )
    args = parser.parse_args()
    signal.signal(signal.SIGALRM, deadline)
    record = {}
    try:
        check(args.real_renewal, record)
    except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError):
        return 1
    finally:
        print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
