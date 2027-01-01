# Decision 1 · A polled Blood client over the C low-level SDK

Accepted for the first Linux AMD64 implementation. The public contract is
[the Blood module API](client.md). [Compatibility](compatibility.md)
records where it differs from other clients. This SDK runs in a module.
The Edge runtime still owns identity, routing, persistence and deployment.

## Why this backend

The acceptance test is a separately fetched Blood package and an application
with no C code. It must send a named, binary output from a named input,
retain properties and expose what happens during disconnect, saturation
and shutdown. All candidates face the same local workloads and count, byte
and time limits. Only the low-level C adapter has passed that full test in
this repository. Other options here are design comparisons.

| Candidate | Benefit | Cost or missing proof |
| --- | --- | --- |
| Azure C SDK low-level (LL) adapter | Existing module identity, signing, subscription, twin and MQTT implementation. One caller drives work. | Native build, blocking workload requests, immediate input settlement and restricted transports. |
| Blood session over existing MQTT and TLS libraries | Control of deadlines, settlement, token renewal and recovery. | Own workload protocol, topic codecs, SAS scope, reconnection and twin sequencing. Needs equivalent failure tests. |
| Blood MQTT implementation with a TLS provider | Most control over protocol behavior. | Maintain a protocol stack. No first-party MQTT or AMQP package found for 0.0.30. The [Blood TLS caveats](https://github.com/anomalyco/blood/blob/v0.0.30/README.md#cryptography-and-tls) also require separate evaluation. |
| Managed C# host calling Blood | Broad reference API. | Adds a runtime and an additional ownership boundary to every module. Useful as an independent comparator. |

The Rust [session owner](https://github.com/jams4code/iotedge-module-rs/blob/a5de046c0d28590c22bceb91e7236eb2d2b7534d/crates/iotedge-module/src/session.rs)
and [capacity accounting](https://github.com/jams4code/iotedge-module-rs/blob/a5de046c0d28590c22bceb91e7236eb2d2b7534d/crates/iotedge-module/src/capacity.rs)
informed the single owner and separate count and byte limits. Consider a
replacement when deferred settlement, responsive cancellation, multiple
identities or another transport becomes a requirement. Require the same
standalone consumer and fault suite, plus independent tests of identity
rotation, renewal, fragmented traffic, bounded resources and interoperability
on a real, authorized runtime before making deployment claims.

## Native boundary

[Setup](../tools/native.py) fetches [Azure IoT C SDK 1.15.0](https://github.com/Azure/azure-iot-sdk-c/tree/97cb2a98767a101d7bfeb51436bd838727d7eef1)
at `97cb2a98767a101d7bfeb51436bd838727d7eef1` and checks its top-level
submodule revisions against the commit. The build enables Edge modules,
MQTT and OpenSSL. AMQP, service clients, sample programs and native logging
are disabled. `HAS_OPENSSL3=OFF` selects the upstream fallback for an
unused certificate request generator. The active MQTT TLS path uses host
OpenSSL. Negative tests change the trust root or certificate IP independently.

Native build output and upstream licenses stay under `dist/native/`.
A C compiler builds the [MQTT](../lib/native/edge.c) and [HTTPS](../lib/native/invoke.c)
adapter sources with warnings as errors.
The adapter and required static archives are combined into
`libazure_iot_edge_v3.a`. The linker also needs host curl, OpenSSL, UUID and
standard system libraries. A fetched package with native C sources could
not reliably resolve the private SDK headers under Blood 0.0.30's dependency
rules. Linking a named archive via `LIBRARY_PATH` keeps paths out of
[the package manifest](../lib/package.blood). There is no packaged binary
release. Treat the local prefix as trusted build output. Its revision stamp
detects stale configuration, while the ABI probe checks the adapter version
and SDK version string. Neither authenticates an arbitrary archive.

[Blood](../lib/native.blood) declares a private service and grants access
through `Edge`. `.Env` permits the environment read and `allow_ffi` permits
native calls. The service exposes no callback entry into Blood. The SDK's
global initialization and HSM state require a process-wide single-owner
guard. The handle, operation slots and queue belong to the client. Do not
use this adapter alongside other owners of the same native globals.

## Ownership and failure

- A linear client owns the handle. One owner serializes submissions, polling
  and close. The C SDK copies submitted data before the call returns. The
  adapter holds no borrowed Blood storage between calls.
- [LL callbacks](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/inc/iothub_module_client_ll.h#L193-L214)
  run in the caller's work step. The adapter copies counted bytes and bounded
  printable text. Blood takes its own copy when consuming a queued event.
  No C pointers escape to the application.
- The [module input callback](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothub_client_core_ll.c#L666-L727)
  settles on return. The [MQTT implementation](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L4023-L4072)
  acknowledges accepted and rejected messages. We accept after a successful
  copy and abandon on failure. Once an input is refused, later inputs cannot
  be acknowledged on that session. This preserves PUBACK order. The caller
  observes overflow even when allocation of a new event failed.
- Every submission reserves a terminal result slot. Only a matching result
  releases its Blood reservation. On close the owner collects queued events,
  keeps the unresolved ledger and destroys the LL client with callback
  storage still valid. Callbacks triggered by destruction cannot convert an
  uncertain send into success. No durable queue or exactly-once guarantee
  exists.

## Deferred method replies

The public [module callback](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothub_client_core_ll.c#L847-L883)
requires an answer on the C stack. To keep Blood code out of native callbacks,
the adapter uses the same [core LL constructor](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothub_module_client_ll.c#L311-L338)
and its extended inbound callback. This is an **internal, revision-specific**
C API. No private struct layout is assumed. Recheck the callback, the MQTT
transport and the [response ownership rules](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L3512-L3545)
before changing the pin or adding a transport. Repeat the
[adapter lifetime checks](lifetime.md) whenever this boundary changes.

The callback copies the name and body and retains the opaque method handle.
Each request receives a process-unique token. The owner removes the handle
before responding. The transport consumes it even on publish failure. Expiry,
disconnect and teardown also consume outstanding handles. A stale queued
request is dropped before delivery. The receive queue bounds memory used by
copied requests and a separate count limits retained handles. The local
deadline is cooperative. MQTT replies are QoS 0 and are never replayed.

On disconnect the adapter releases queued calls before reserving room for
the connection event. The pinned [telemetry timeout path](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L2489-L2520)
can reconnect without restoring subscription flags. The native build applies
a [local transport patch](../tools/restore-topics.patch) to the disposable
pinned source. Only that layer can inspect CONNACK's session-present bit.
On a fresh session it schedules the existing input, twin reply, desired
patch and method filters and waits for a new twin response SUBACK before
sending pending reads. A resumed session retains the broker's filters and
any already scheduled work. If a second timeout interrupts the replacement
SUBSCRIBE before SUBACK, the transport retries those active filters even
on a retained session. Session presence alone cannot confirm installation. No callback registration is toggled. The patch
digest is part of the local build stamp. Move an old `dist/native/sdk`
aside and run `make setup-native` again when the stamp changes. Recheck
this patch on a pin update and remove it when upstream covers both paths.

The broker can restore subscriptions after a crash. On graceful close we
request a method unsubscribe. When methods are disabled we copy the pinned
MQTT provider table and suppress its method subscribe function. This keeps
a cleanup callback without requesting any methods. If the broker nevertheless
delivers one, the callback consumes its handle with a 404 instead of handing
it to Blood. The default core callback would leave the handle allocated.

## Calling through Edge Hub

The [outbound LL method calls](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/inc/iothub_module_client_ll.h#L339-L384)
block and ignore the requested timeout. The [invocation adapter](../lib/native/invoke.c)
uses libcurl multi on the same polling thread. Each work step advances
active calls independently of MQTT reconnect pacing. It needs libcurl with
[CAINFO_BLOB](https://curl.se/libcurl/c/CURLOPT_CAINFO_BLOB.html), Unix sockets
and [asynchronous DNS](https://curl.se/libcurl/c/CURLOPT_NOSIGNAL.html).
An unsupported resolver fails submission with `NativeFailure`.

1. Snapshot the validated environment at open. Fetch the trust bundle over
   the workload Unix socket for each call. Require a single complete JSON
   object at each workload step and a readable PEM certificate before signing.
2. Ask the workload to sign the URL-encoded module resource and expiry.
   Only the module identity and a short-lived signature enter the request.
   No signing key enters Blood.
3. Send the authenticated POST to the [gateway method endpoint](https://github.com/Azure/iotedge/blob/dce73b65ab52da2126a1feab6231fa1c707ac8a4/edge-hub/core/src/Microsoft.Azure.Devices.Edge.Hub.Http/controllers/TwinsController.cs).
   Use the workload trust bundle and check the gateway hostname. Disable
   proxy discovery and TLS session reuse. Do not follow redirects. Reserve
   space for the terminal event before submitting any I/O.
4. Strip the gateway envelope in Blood. Preserve the returned JSON value
   without converting its numbers to floating point. Return HTTP failures
   separately from application statuses. Workload data, authorization
   headers and HTTP error bodies never cross the FFI.

The deadlines for all three stages share one monotonic clock. Expire old
calls before advancing libcurl and recheck after each transfer. On close,
remove outstanding handles before releasing their result slots. The local
timeout and shutdown paths cannot retract a request already sent.

## Timing and recovery

The [workload adapter](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/provisioning_client/adapters/hsm_client_http_edge.c#L405-L440)
performs synchronous requests with a 60-second time check. The local signer
checks the requested key, algorithm, module scope and expiry, then returns a
synthetic digest. It demonstrates the call path and use of the response.
Live authorization and device certificate rollout remain unverified.
[The rotation rehearsal](../tools/check_rotation.py) uses disposable trust
anchors and a synthetic signer. MQTT reads trust on open. After a trust
change, drain what can be confirmed, close and reopen to retrieve a new
bundle. Reconnecting the existing handle does not reload it. The fixture
checks the original endpoint, rejects the replacement with the old bundle
and confirms an input and output after reopening. HTTPS requests fetch
trust independently per call. The same client rejects an untrusted endpoint
before sending HTTP and succeeds after the workload supplies the new bundle.

The pinned [authorization default](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothub_client_authorization.c#L24-L36)
is 3,600 seconds. The [MQTT work loop](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L2899-L2936)
disconnects after 80 percent of that interval, about 48 minutes with
regular polling. An expired-token event can precede successful automatic
recovery. Keep polling and handle failures and pending IDs. A workload
outage can delay recovery beyond the nominal interval. The release test
requires this event, a new signed expiry and digest, and working subscriptions after
one rejected signing request. See the
[real-duration procedure](../.agents/skills/verify-azure-iot-sdk-blood/SKILL.md#authentication-rehearsal).

The C SDK marks a [connection attempt](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L2731-L2787)
only after signing succeeds. A failed signer can therefore receive a request
on every work step before transport retry policy applies. The adapter uses
a monotonic clock to space unauthenticated steps by 100 ms, starting with
one immediate attempt. Queued results, connected work and teardown bypass
this limit. The trade-off is a few extra steps of startup latency. The
signer tests check both the request count under persistent failure and a
successful exchange after three HTTP 500 responses.

The [MQTT implementation](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L46-L65)
has separate clocks. Their enforcement depends on continued polling and
transport state. They do not bound time spent waiting in a local queue.

| Wait | Behavior of the pinned backend |
| --- | --- |
| CONNACK | 30 seconds by default. Configurable independently of retry policy. |
| Published telemetry | [Resend after more than 60 s and time out around 120 s](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L2498-L2545). Reconnection can alter resend scheduling. |
| On-demand twin GET | 60 s backend timeout. An unusable response completes with `TwinFailed`. |
| Reported state | 300 s backend timeout. A timeout can produce status 408. |

The restart case deliberately drops the session after PUBLISH and before
PUBACK. In local runs the subscribed client took about 61 seconds to resend
with the original packet ID and DUP flag, then processed another input.
The timeout case withholds PUBACK across the resend and observes both
`TimedOut` and a disconnect. A caller that stops waiting sooner must either
continue polling for a late result or close with uncertainty. A caller
deadline cannot interrupt an in-progress native call. Use a separate process
if a hard external deadline is essential.

## Workload stalls and process supervision

Use a supervised process if stop latency matters. One thread owns the client.
Neither the example's 15 s loop deadline nor another task on that thread
can interrupt a synchronous native call. A second thread must never close
or free a client while the owner is busy. The backend checks elapsed wall
time between work steps. A blocked step or a wall clock adjustment can delay
that check indefinitely. Treat the following as measurements, never upper
bounds for a deployment.

Run `make sdk-build` and then
`python3 -E -s -B tools/check_stalls.py --timeouts` on Linux AMD64 with
loopback port 8883 free. This uses disposable processes, a Unix socket
and synthetic MQTT and HTTPS peers. Short cases run in `make sdk-check`.
The two optional silent peers add about two minutes. Each short case has
a 20 s watchdog, each silent timeout case has 82 s. The JSON reports
monotonic elapsed times in milliseconds, outcomes and request counts.

| Withheld response | Observed on Linux AMD64 with the pinned backend |
| --- | --- |
| Trust bundle delayed 1.4 s | Construction took 1.40 s. The longest poll took 3 ms. Input and output then succeeded. |
| Signing delayed 1.4 s and three HTTP 500s | One poll took 1.40 s. The shortest interval between sign starts was 103 ms. Attempt four connected and forwarded. |
| Silent trust peer | Construction failed with `WorkloadUnavailable` after 60.92 s without signing. A new process retrieved trust and forwarded. |
| Silent signer | One poll took 60.53 s. Signing retried and the same client forwarded. |
| Stop during either silent request | The default SIGTERM action stopped the test process in about 1 ms. The peer observed EOF and a replacement process forwarded. |

A one-second outbound method expired during a 1.4 s MQTT signing step.
The first poll could already start the method's own trust request. On
resuming, the client returned one `MethodFailed` with `TimedOut` and released
both reservations. No new request for that operation reached the workload
peer or the gateway after expiry. A fresh call reached the peer and returned
HTTP 200 with application status 404. An earlier request already sent to
a target may still have taken effect. Expiry is processed before the next
MQTT step. Another blocking signing attempt in that step can still delay
delivery of the queued timeout event to the caller.

For orderly stop, stop accepting new work, poll to a chosen drain deadline,
then close on the owner thread. Measured close after recovery took about
50 ms. Set a separate supervisor deadline for the **whole** interval,
including construction and close. If the owner stops responding, terminate
the isolated process, escalate to SIGKILL after a bounded grace period if
needed, and wait for exit before starting a new instance with backoff.
Forced termination skips cleanup. Record outstanding work outside the
process, reconcile uncertain effects before retrying and use idempotent
operations. There is no in-process hard stop guarantee.
