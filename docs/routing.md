# Observe routed delivery

Use the [private Edge lab](acceptance.md) on a clean, trusted Linux
AMD64 checkout with x86-64-v3 instructions. Follow its rootless Podman
setup and pull both pinned runtime images first. The ordinary offline
verifier acknowledges MQTT publications without routing them. This
separate release exercise uses the running Hub and a downstream observer.
It needs no Azure credentials.

```sh
set -eu
mkdir -p dist/acceptance
python3 -E -s -B tools/check_routing.py >dist/acceptance/routing.json
cat dist/acceptance/routing.json
```

[The runner](../tools/check_routing.py) starts three empty labs, in order.
Each uses a new private network, separate keys, the same commit and the
same inspected images. If any image identity changes, repeat all phases
together. No existing deployment is modified. Each lab must report
`restored_empty_lab` and the overall status must be `passed`.

## Follow a synthetic ID

The [source and sink](../tools/routing_probe.py) authenticate as different
modules with separate MQTT sessions. The sink waits for its subscription
before the source publishes. An independent method caller reads the
[Blood filter's ledger](../tests/module/routing.blood) without using an
output route. The ledger records input IDs, local send submissions and
matching delivery acknowledgments. Operation IDs are local to one client
and start again when it reopens. The source sends each ID once.

| Lab | Input ID | Evidence required |
| --- | --- | --- |
| Normal | 1 | Default send, output PUBACK and sink input `plain` |
| Normal | 2 | Named send on `output1`, output PUBACK and sink input `named` |
| Normal | 3 | Accepted by the filter, deliberately withheld before sending, no sink receipt |
| Normal | 9 | Hold the accepted input in memory until overflow and deliver it through the reopened client |
| Normal | 4 | Oversized for the first handle, overflow and reopen, record any subsequent delivery |
| Normal | 5 | New input after reopen, output PUBACK and sink receipt |
| Missing route | 7 | Working default path to the same sink |
| Missing route | 6 | Named output acknowledged despite the absent named route, no sink receipt in the window |
| Restored | 8 | New named output acknowledged and received |

Only the named route is omitted in the middle lab. The default route
selects the `plain` property on filter messages. The named route requires
the actual `output1` endpoint. The sink checks source device and module,
input name, numeric message ID, correlation ID, escaped properties, exact
bytes and length. It records SHA-256 digests and all matching receipts.
Each phase continues listening for three seconds after the last expected
outcome. The elapsed times follow source order and include polling,
method round trips and possible retries. They are observations within a
bounded window. A missing receipt can still arrive later.

## Understand the failure window

Input acceptance permits an early MQTT acknowledgment to the gateway.
The application can fail before it submits a corresponding output.
ID 3 models this gap by intentionally discarding the accepted message.
A source PUBACK, a successful local submission, an output PUBACK and a
sink receipt are four different observations. None confirms cloud ingestion.

ID 4 has a 1,200-byte body. It is the only new stimulus while the
512-byte receive budget is exhausted. The SDK does not expose the
refused body. The test infers its ID from the controlled sequence.
Immediately before sending ID 4, the observer requires the first handle,
settled IDs 1 and 2, and accepted ID 9 held without an output submission.
The filter drains events up to overflow, requires `ReopenRequired`,
checks close for unread and unconfirmed work, and reopens with a
16,384-byte budget. ID 9 must now get both a PUBACK and a sink receipt.
It can then accept a retry of ID 4 and the fresh ID 5. An observed run received both. Do not assume a retry, its timing
or exactly-once delivery. The report separates an acceptance after
initial refusal from repeated accepted IDs and duplicate sink receipts.
Use application IDs and durable storage if recovery requires them.
