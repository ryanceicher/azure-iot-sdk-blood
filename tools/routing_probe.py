"""Independent source, sink and bounded accounting for the released gateway."""

import hashlib
import json
import select
import sys
import time
from collections import Counter
from urllib.parse import parse_qsl, quote, urlencode

from acceptance_probe import connect, ready
from edge_peer import require

INPUT = "devices/board/modules/sink/inputs/"
OUTPUT = "devices/board/modules/source/messages/events/"
CASES = {"normal": (1, 2, 3, 9, 4, 5), "missing_route": (7, 6), "restored": (8,)}
WINDOW = 3


def payload(key):
    # ID 4 exceeds only the first session's 512-byte receive budget.
    return bytes([key, 0, 255]) * (400 if key == 4 else 8)


def properties(key):
    kind = "plain" if key in (1, 7) else "named"
    return {"$.mid": str(key), "$.cid": f"trace-{key}", "kind": kind, "tag": "v =%x"}


def observed(topic, body):
    require(topic.startswith(INPUT), "unexpected destination")
    route, raw = topic.removeprefix(INPUT).split("/", 1)
    pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    fields = dict(pairs)
    key = int(fields["$.mid"])
    expected = {**properties(key), "$.cdid": "board", "$.cmid": "filter"}
    require(fields == expected and len(pairs) == len(expected), "metadata or source changed")
    require(route == expected["kind"] and body == payload(key), "wrong input or body")
    return dict(
        id=key,
        input=route,
        bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
        properties=fields,
    )


def receive(sink, received, seconds):
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        if not sink.sock.pending() and not select.select([sink.sock], [], [], left)[0]:
            break
        item = sink.receive()
        if item:
            topic, body, mid = item
            receipt = observed(topic, body)
            require(mid and len(received) < 128, "expected bounded QoS 1 traffic")
            sink.ack(mid)
            received.append(receipt)


def reached(ledger, key):
    if key == 9:
        return 9 in ledger["deferred"]
    if key == 4:
        return ledger["reopened"] and 9 in ledger["acknowledged"]
    return key in ledger["withheld" if key == 3 else "acknowledged"]


def check_before(state):
    require(
        state["reopened"] is False
        and state["accepted"] == [1, 2, 3, 9]
        and state["queued"] == state["acknowledged"] == [1, 2]
        and state["deferred"] == [9]
        and not state["drained"],
        "wrong pre-overflow state",
    )


def run(phase):
    results = {"source_pubacks": [], "received": [], "elapsed_ms": []}
    source = connect("board/source")
    with source.sock:
        sink = connect("board/sink", "devices/board/modules/sink/#")
        with sink.sock:
            ready(
                "filter", "ledger", lambda state: isinstance(state, dict) and not state["accepted"]
            )
            for key in CASES[phase]:
                props = {**properties(key), "$.on": "out"}
                topic = OUTPUT + urlencode(props, quote_via=quote)
                if key == 4:
                    before = ready("filter", "ledger", lambda state: isinstance(state, dict))
                    check_before(before)
                    results["before"] = before
                started = time.monotonic()
                source.publish(topic, payload(key), key)
                require(source.packet() == (64, key.to_bytes(2, "big")), "source PUBACK missing")
                results["source_pubacks"].append(key)
                # Keep servicing the sink while the gateway may be retrying an earlier input.
                end = time.monotonic() + 75
                while time.monotonic() < end:
                    receive(sink, results["received"], 0.2)
                    ledger = ready("filter", "ledger", lambda state: isinstance(state, dict))
                    if reached(ledger, key) and (
                        key in (3, 6, 9)
                        or any(r["id"] == (9 if key == 4 else key) for r in results["received"])
                    ):
                        results["elapsed_ms"].append(round((time.monotonic() - started) * 1000))
                        break
                else:
                    raise TimeoutError("missing delivery or recovery")
            receive(sink, results["received"], WINDOW)
            results["ledger"] = ready("filter", "ledger", lambda state: isinstance(state, dict))
    return results


def counts(values):
    return {str(k): n for k, n in sorted(Counter(values).items())}


def account(phase, evidence):
    source = CASES[phase]
    receipts, ledger = evidence["received"], evidence["ledger"]
    require(isinstance(receipts, list) and len(receipts) <= 128, "invalid receipt count")
    received = [item["id"] for item in receipts]
    times = evidence["elapsed_ms"]
    require(
        isinstance(times, list)
        and len(times) == len(source)
        and all(type(n) is int and 0 <= n <= 180000 for n in times),
        "wrong timings",
    )
    accepted, queued = ledger["accepted"], ledger["queued"]
    acked, withheld = ledger["acknowledged"], ledger["withheld"]
    require(tuple(evidence["source_pubacks"]) == source, "source confirmation mismatch")
    for values in (accepted, queued, acked, withheld, received):
        require(
            isinstance(values, list)
            and len(values) <= 128
            and all(type(key) is int and key in source for key in values),
            "unexpected IDs",
        )
    for item in receipts:
        key = item["id"]
        require(
            item
            == dict(
                id=key,
                input=properties(key)["kind"],
                bytes=len(payload(key)),
                sha256=hashlib.sha256(payload(key)).hexdigest(),
                properties={**properties(key), "$.cdid": "board", "$.cmid": "filter"},
            ),
            "unverified receipt",
        )
    overloaded = phase == "normal"
    require(ledger["reopened"] is overloaded, "wrong overflow outcome")
    if overloaded:
        check_before(evidence["before"])
        require(accepted[:4] == evidence["before"]["accepted"], "changed pre-overflow inputs")
    require(
        ledger["deferred"] == ledger["drained"] == ([9] if overloaded else []), "missing held input"
    )
    require(set(accepted) >= set(source) - {4}, "module missed a required input")
    require(withheld == [key for key in accepted if key == 3], "wrong withheld input")
    require(queued == [key for key in accepted if key != 3], "wrong output submissions")
    require(Counter(acked) == Counter(queued), "unsettled output IDs")
    require(set(received) == set(acked) - {6}, "unexpected sink receipt or loss")
    # Only validated synthetic IDs and deterministic expectations reach the host report.
    return {
        "source_pubacks": list(source),
        "accepted": accepted,
        "withheld": withheld,
        "held_before_overflow": ledger["deferred"],
        "drained_after_reopen": ledger["drained"],
        "submitted": queued,
        "output_pubacks": acked,
        "sink": receipts,
        "elapsed_ms": times,
        "received_counts": counts(received),
        "missing_at_sink": sorted(set(source) - set(received)),
        "refused_first_session": [4] if overloaded else [],
        "accepted_after_refusal": [key for key in accepted if key == 4],
        "repeated_inputs": counts([k for i, k in enumerate(accepted) if k in accepted[:i]]),
        "duplicate_receipts": counts([k for i, k in enumerate(received) if k in received[:i]]),
        "reopened": overloaded,
        "observation_tail_seconds": WINDOW,
    }


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1])))
