---
name: verify-azure-iot-sdk-blood
description: Build the Blood ModuleClient and replay local workload, MQTT, delivery, shutdown and twin scenarios to diagnose a change or collect PR evidence.
---

# Verify the module client

On Windows AMD64, use the [Windows prerequisites](../../../docs/windows.md)
and run `.\tools\windows.ps1 setup` then `.\tools\windows.ps1 verify` in a
trusted checkout. Use `build` for a rebuild and `check` for the full SDK run.
For selected cases below use `python.exe` in place of `python3`. The workload
uses plain HTTP on a temporary IPv4 loopback port with synthetic data only.
Check the host and workload transport in the printed JSON record.

On Linux AMD64, use a trusted checkout. The [prerequisites](../../../CONTRIBUTING.md#trusted-setup)
include OpenSSL and the C build tools. From the root, run `make doctor`.
If needed, run `make setup-blood setup-native` for the pinned downloads.
A stale or partial native install should be inspected and moved aside
before setup. Build with `make sdk-build` to refresh the adapter and
applications. Serialize compiler commands and verifier runs.

## Replay

Run the [driver](../../../tools/verify_edge.py) with its default applications.

```sh
python3 -E -s -B tools/verify_edge.py --case environment --case lost-ack --case forward
```

The driver binds `127.0.0.1:8883` before launching each module. If occupied,
use another isolated network namespace or wait for the current verifier.
Leave the existing listener alone. The driver creates a temporary workload
socket, trust material and synthetic process environment. Do not run the
binaries directly with inherited credentials or point the peer at live Edge.

- `environment` rejects invalid settings and trust retrieval failure.
- `lost-ack` confirms that a wrong PUBACK leaves the send unresolved.
- `forward` verifies signing scope, a TLS MQTT CONNECT, binary input, named
  output and correlation metadata. The child must wait for peer PUBACK.

Use `--case methods --case method-limits --case method-reconnect --case method-opt-out --case method-timeout` for the
method server, out-of-order replies, concurrent telemetry and reported state,
expiry, overload and restored subscriptions after opting out. The last case
withholds PUBACK for about 120 s and checks the retransmission, timeout,
disconnect, new telemetry, input ACK, twin snapshot and patch, and a method
reply on a fresh session. Replies use QoS 0. Use `--case timeout-resumed`
for the same timeout with retained filters and an explicit twin read.
`--case timeout-interrupted` staggers two sends by five seconds and withholds
the replacement SUBACK through the second expiry. A resumed third session
must request the unconfirmed filters again. Use
`--case subscription-reconnect` for an ordinary drop with methods disabled.
Compare session-present flags, filter counts, publication IDs and both
directions of PUBACK in the saved record.

Use `--case invoke --case invoke-failures --case invoke-close --case invoke-paused`
to exercise concurrent HTTPS calls, MQTT progress, failures and deadlines.
Add `--case invoke-trust --case invoke-hostname --case invoke-bundle --case invoke-sign --case invoke-digest`
for certificate and workload failures. Use `--case invoke-pem --case invoke-trust-json --case invoke-sign-json`
to check malformed local responses before any gateway connection. The [gateway peer](../../../tools/method_peer.py)
uses a temporary loopback port. Check the HTTPS counts and TLS versions in
the record. Negative trust tests must observe no HTTP request.

Use `--help` for other cases, including `twins`, `overflow`, `restart`
(about 61 s) and `timeout` (about 120 s). For full evidence run
`make sdk-check`. It builds a fresh Git consumer and validates the
[compatibility inventory](../../../docs/compatibility.md) against the run.

## Interrupted twins

After `make sdk-build`, run the six short cases in the regular SDK suite
or select them explicitly. The separate slow case runs both real backend
timers concurrently. Use a separate six-minute test budget after building.
Its wall deadline is 340 seconds. This keeps the five-minute wait outside
the ordinary PR job. Run the slow case for release evidence and on backend
or ledger changes.

```sh
python3 -E -s -B tools/verify_edge.py \
  --case twin-get-fresh --case twin-get-resumed --case twin-get-close \
  --case twin-report-fresh --case twin-report-resumed --case twin-report-close
python3 -E -s -B tools/verify_edge.py --case twin-deadlines
```

The interrupted cases drop a socket after receiving one explicit request.
The peer sends a consecutive patch, stale snapshot, late replies and
duplicates. The app checks operation IDs, count and byte reservations,
then recovers with a snapshot, patch and report. Closing during the drop
must leave the exact operation unconfirmed. The slow case withholds both
responses, checks the GET failure first and the report status 408 second,
then injects delayed replies during a successful read and report. Require
a passed record for each requested case. Ordinary runs omit the slow case.

## Inspect and finish

Reopen the printed JSON path under `dist/verification/`. Check the expected
cases, outcome, head, dirty flag, binary digests, workload counts, observed
transport, elapsed times and packet IDs. Missing CONNECT is expected in
several negative cases. For `restart` compare both session records, the
repeated ID, DUP flag and later acknowledged publication. Preserve failed
attempts alongside recovery. A passing local simulation establishes no
downstream route or cloud receipt.

The harness terminates child processes and releases listeners, sockets and
temporary keys on exit. If interrupted, confirm the port is free and use
only the run's own temporary directory for cleanup. Keep generated reports
out of the index. Summarize evidence without payloads or credentials.

## Authentication rehearsal

Run on a clean reviewed revision with a free loopback MQTT port. Rebuild
both binaries before collecting evidence. Retain the commit and binary
digests alongside the summary. Use only these disposable peers.

```sh
set -eu
git rev-parse HEAD
make sdk-build
sha256sum dist/exercise dist/filter
python3 -E -s -B tools/check_rotation.py
python3 -E -s -B tools/check_rotation.py --real-renewal >dist/renewal.json
```

The default check is also part of `make sdk-check`. It replaces MQTT and
HTTPS trust anchors and drops a connection to test signing failure and
recovery. This short control cannot demonstrate renewal. The opt-in run
keeps a module alive across the actual refresh threshold, answering
keepalives. Allow about 48 minutes, with a 3,060-second deadline for the
renewal case and 35 seconds for each rotation. Do not suspend the host.

Require a zero exit and three passed results including `real-renewal`.
A missing case or report is incomplete. The renewal case requires two
authenticated sessions, three signing attempts including one temporary
failure, one MQTT trust fetch, a different signed expiry, a correlated
telemetry delivery, input acknowledgment, twin snapshot and patch, and
method ping on each session. The rotation cases check rejection and
recovery on MQTT reopen and HTTPS per-call trust fetch. Keep timing,
counts and outcomes only. No identity, key, token, certificate, request
or response belongs in evidence. The fixture cannot establish live
authorization or production certificate rollout.
