"""Second build and protocol exchanges in a fresh loopback-only network namespace."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

from check_adapter import digest
from check_candidate import EXAMPLES, build
from edge_peer import laboratory, require
from method_peer import gateway
from verify_edge import finish, methods, route


def exchange(name, binary):
    with laboratory() as lab:
        if name == "filter":
            route(lab, binary)
        elif name == "methods":
            methods(lab, binary)
        else:
            # Exercise the published example's default port without ever
            # opening a listener in the operator's network namespace.
            for fault in ("trust", None):
                with gateway(lab, fault, port=443) as server:
                    with lab.run(binary, "device", "leaf", "probe", "{}") as child:
                        if fault:
                            finish(child, 2, b"Call failed: MethodFailure.Transport\n")
                            require(
                                server.attempts == 1 and not server.requests, "bad TLS rejection"
                            )
                        else:
                            finish(child, expected=b"Method returned 200 null\n")
                            require(server.requests == 1 and server.seen == {"probe"}, "bad reply")
        result = {
            "status": "passed",
            "mqtt_sessions": len(lab.sessions),
            "sign_requests": lab.workload.sign_requests,
            "trust_requests": lab.workload.trust_requests,
        }
        if name == "invoke":
            result.update(untrusted="rejected-before-http", recovery_status=200)
        return result


def main(exe, rev, url):
    # Do not change any interface if launched by hand outside the namespace.
    require([name for _, name in socket.if_nameindex()] == ["lo"], "unexpected interface")
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True, timeout=5)
    work = Path.cwd()
    require(not (work / "source").exists(), "source checkout still present")
    offline = {}
    peers = {}
    step = "rebuild"
    try:
        for name in EXAMPLES:
            step = "rebuild-" + name
            offline[name] = build(work, os.environ, exe, rev, url, name, True)
            step = "simulate-" + name
            binary = work / "rebuild" / name / "app"
            require(digest(binary) == offline[name]["binary_sha256"], "binary changed")
            peers[name] = exchange(name, binary)
        step = "peers-complete"
    except (OSError, ValueError, EOFError, LookupError, RuntimeError, subprocess.SubprocessError):
        pass  # The parent requires the final step and fails with the last safe checkpoint.
    print(json.dumps({"step": step, "offline": offline, "simulated": peers}))


if __name__ == "__main__":
    main(*sys.argv[1:])
