"""Stress a sanitized Blood owner and the private native adapter on loopback."""

import argparse
import contextlib
import io
import json
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import blood_toolchain as tool
import native
from edge_peer import GET, REPORT, TELEMETRY, TWIN_RES, laboratory
from method_peer import gateway
from verify_edge import SOURCE, call, deadline, output, reply, twin_request

ROOT = tool.ROOT
# Release-mode identical code folding triggers LLD diagnostics for the
# packaged Ubuntu 24.04 compiler-rt objects. Keep optimization and all
# sanitizer checks without relaxing the compiler's clean output gate.
PROFILE = ("--dev", "--opt", "2", "--asan", "--frozen")


class LifetimeFailure(ValueError):
    """Only fixed local assertions can supply a shareable failure reason."""


def require(condition, reason):
    if not condition:
        raise LifetimeFailure(reason)


def failure_reason(problem):
    return str(problem) if isinstance(problem, LifetimeFailure) else type(problem).__name__


def build(stage):
    native.verify()
    with tool.locked_toolchain() as (root, version):
        tool.verify_release(root, version)
        exe, cc = tool.compiler(root, version)
        with patch.dict(os.environ, CC=str(cc)):
            for name, source in (("edge", "tests/lifetime.c"), ("invoke", "lib/native/invoke.c")):
                native.compile_c(
                    "-O1",
                    "-g",
                    "-fno-omit-frame-pointer",
                    "-fsanitize=address,undefined",
                    "-fno-sanitize-recover=all",
                    "-c",
                    ROOT / source,
                    "-o",
                    stage / f"{name}.o",
                )
        (stage / "sdk").symlink_to(native.SDK)
        commands = ["CREATE libazure_iot_edge_v3.a", "ADDMOD edge.o", "ADDMOD invoke.o"]
        commands.extend(f"ADDLIB sdk/lib/lib{name}.a" for name in native.LIBRARIES)
        native.run(
            "ar", "-M", input="\n".join([*commands, "SAVE", "END", ""]), text=True, cwd=stage
        )
        env = {
            **tool.build_env(stage, cc),
            "LIBRARY_PATH": str(stage),
            "BLOOD_PKG_CACHE": str(stage / "cache"),
        }
        app = stage / "stress"
        tool.run(
            [exe, "build", "exercise.main", *PROFILE, "-o", app],
            cwd=ROOT,
            env=env,
        )
        return app


def mixed(peer):
    pending = {GET, REPORT, TELEMETRY}
    while pending:
        topic, body, mid = peer.publication()
        path, _, rid = topic.partition("?$rid=")
        require(path in pending, "duplicate or unexpected operation")
        pending.remove(path)
        if mid:
            peer.ack(mid)
        if path == TELEMETRY:
            require(body == bytes(range(256)) and mid, "wrong telemetry")
            continue
        require(rid.isdecimal(), "invalid twin correlation")
        if path == GET:
            require(body == b"", "unexpected read body")
            peer.publish(TWIN_RES + "200/?$rid=" + rid, b'{"desired":{"$version":2}}')
        else:
            require(body == b"{}", "unexpected report")
            peer.publish(TWIN_RES + "204/?$rid=" + rid, b"")
    require(peer.acks == [7], "wrong input acknowledgments")


def exchange(lab, server, cycle, child):
    server.accepted = threading.Event()
    server.release = threading.Event()
    server.seen = set()
    with lab.accept() as peer:
        peer.connack()
        twin_request(peer, GET, 200, b'{"desired":{"$version":1}}')
        call(peer, "large", "full", b'"' + b"x" * 1024 + b'"')
        reply(peer, "full", 429)
        if not cycle:
            call(peer, "expire", "expired")
            reply(peer, "expired", 504)
        call(peer, "relay", "mix")
        peer.input(bytes(range(256)), SOURCE)
        mixed(peer)
        reply(peer, "mix", 200, b"null")
        output(peer, b"*", {})
        require(server.accepted.wait(4) and server.seen == {"read", "close"}, "missing HTTPS call")
        call(peer, "hold", "deferred")
        if cycle % 2 == 0:
            call(peer, "sync", "sync")
            reply(peer, "sync", 200, b"null")
        else:
            return child.stdout.readline()
    return child.stdout.readline()


def check_samples(samples, count):
    require(len(samples) == count and count >= 8, "incomplete lifetime run")
    for cycle, row in enumerate(samples):
        expected = 3 + (cycle % 2 == 0) + (cycle == 0)
        require(
            row["owners"] == 0 and row["acquired"] == row["consumed"] == expected,
            "live or missing method handles",
        )
        require(row["fds"] == samples[0]["fds"], "descriptor count changed")
    # First printf initializes stdout's buffer. Compare the same close path
    # after warm-up, independent of ASan's free quarantine and RSS.
    for i in range(4, count):
        require(
            samples[i]["live_bytes"] <= samples[2 + i % 2]["live_bytes"],
            "live allocations grew after warm-up",
        )


def exercise(app, count, record):
    samples = record["samples"]
    with laboratory() as lab, gateway(lab) as server:
        mode = "lifetime-long" if count == 100 else "lifetime"
        env = {
            **lab.env,
            "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
            "UBSAN_OPTIONS": "halt_on_error=1",
        }
        with lab.run(app, mode, str(server.server_port), env=env) as child:
            try:
                for cycle in range(count):
                    signal.alarm(15)
                    line = exchange(lab, server, cycle, child)
                    server.release.set()
                    require(
                        re.fullmatch(rb"[0-9]+( [0-9]+){4}\n", line), "missing lifetime counters"
                    )
                    owners, acquired, consumed, fds, live = map(int, line.split())
                    samples.append(
                        dict(
                            owners=owners,
                            acquired=acquired,
                            consumed=consumed,
                            fds=fds,
                            live_bytes=live,
                        )
                    )
            finally:
                signal.alarm(0)
                if len(samples) < count and child.poll() is None:
                    child.kill()
                out, err = child.communicate(timeout=10)
                record["exit_code"] = child.returncode
                record["diagnostics"] = [
                    name
                    for name, key in (
                        ("ASan", b"AddressSanitizer"),
                        ("UBSan", b"runtime error:"),
                        ("LSan", b"LeakSanitizer"),
                    )
                    if key in err
                ]
            require(child.returncode == 0 and not out and not err, "sanitizer or child failure")
        require(len(lab.sessions) == count and server.requests == count * 2, "missing traffic")
    check_samples(samples, count)
    record.update(
        accepted=6 * count,
        completed=4 * count,
        unread=0,
        unconfirmed=2 * count,
        overload_429=count,
        expired_504=1,
        mqtt_sessions=len(lab.sessions),
        https_requests=server.requests,
        forced_disconnects=count // 2,
    )


def revision():
    require((ROOT / ".git").exists(), "run the lifetime check in a Git checkout")
    return {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--long", action="store_true", help="100 cycles instead of eight")
    args = parser.parse_args()
    count = 100 if args.long else 8
    directory = ROOT / "dist/lifetime"
    directory.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC)
    path = directory / (started.strftime("%Y%m%dT%H%M%S.%fZ") + ".json")
    record = dict(
        started=started.isoformat(),
        status="failed",
        evidence="simulated",
        cycles=count,
        samples=[],
        platform=platform.system() + "-" + platform.machine(),
        blood_pin=tool.pin(),
        blood_flags=PROFILE,
        azure_c_pin=native.REVISION,
        sanitizer_flags=["address", "undefined", "detect_leaks=1"],
        stage="build",
    )
    clock = time.monotonic()
    signal.signal(signal.SIGALRM, deadline)
    try:
        record.update(revision())
        with tempfile.TemporaryDirectory(prefix="blood-lifetime-") as work:
            with contextlib.redirect_stdout(io.StringIO()):
                app = build(Path(work))
            record.update(executable_sha256=tool.digest(app).hex(), stage="mixed traffic")
            exercise(app, count, record)
            require(
                revision() == {"head": record["head"], "dirty": record["dirty"]}, "checkout changed"
            )
        record.update(status="passed", stage="complete")
        return 0
    except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError) as problem:
        record["failure"] = failure_reason(problem)
        return 1
    finally:
        record["seconds"] = round(time.monotonic() - clock, 3)
        path.write_text(json.dumps(record, indent=2) + "\n")
        reason = f" ({record['failure']})" if "failure" in record else ""
        print(
            f"Lifetime {record['status']} at {record['stage']}{reason} "
            f"after {len(record['samples'])} cycles. See {path.relative_to(ROOT)}"
        )


if __name__ == "__main__":
    sys.exit(main())
