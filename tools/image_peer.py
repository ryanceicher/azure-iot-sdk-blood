"""Peer side of the isolated module image smoke test. No Docker socket or host network."""

import json
import sys
import time
from pathlib import Path

from edge_peer import laboratory, require
from method_peer import gateway
from verify_edge import BODY, PROPERTIES, SOURCE, output


def ready(lab):
    # Only these local synthetic values are shared with the module. The
    # workload socket must be accessible, but the TLS key must stay private.
    settings = Path("/shared/module.env")
    temp = settings.with_suffix(".tmp")
    temp.write_text("".join(f"{key}={value}\n" for key, value in lab.env.items()))
    temp.rename(settings)


def run(case):
    # The server key stays in the fixture's private temporary directory.
    with laboratory(socket_dir=Path("/shared")) as lab:
        if case == "forward":
            ready(lab)
            with lab.accept(timeout=30) as peer:
                peer.ready()
                peer.input(BODY, {**SOURCE, **PROPERTIES})
                mid = output(peer)
                require(peer.acks == [7], "unexpected input acknowledgement")
                peer.ack(mid)
        else:
            with gateway(lab, port=443) as server:
                ready(lab)
                require(server.accepted.wait(30), "caller did not reach HTTPS")
                require(server.seen == {"probe"}, "unexpected invocation")
        result = {
            "case": case,
            "sessions": lab.sessions,
            "https": lab.https,
            "trust": lab.workload.trust_requests,
            "sign": lab.workload.sign_requests,
        }
        # Remain in the isolated network namespace until the module exits.
        for _ in range(200):
            if Path("/shared/finished").exists():
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("module did not finish")
    print(json.dumps(result))


if __name__ == "__main__":
    run(sys.argv[1])
