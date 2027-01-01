"""Second build and protocol exchanges in a fresh loopback-only network namespace."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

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
                            finish(child, 2, b"Call failed: Transport\n")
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
    offline = {name: build(work, os.environ, exe, rev, url, name, True) for name in EXAMPLES}
    peers = {name: exchange(name, work / "rebuild" / name / "app") for name in EXAMPLES}
    print(json.dumps({"offline": offline, "simulated": peers}))


if __name__ == "__main__":
    main(*sys.argv[1:])
