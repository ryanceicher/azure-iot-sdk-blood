# Building a Blood module

The [v0.1.0 API](compatibility.md#v010-support-contract) targets
Linux AMD64, Blood 0.0.30 and the IoT Edge 1.6 module environment.
It supports one active client in a process and MQTT
over TLS on TCP port 8883, plus HTTPS for direct method invocation. See the
[upgrade policy](compatibility.md#upgrade-policy) before changing a pin and
[delivery limits](compatibility.md#meaning-of-delivery) before relying on a PUBACK.

## Run the example locally

For native Windows development, see the [PowerShell workflow](windows.md).
The commands and environment settings below describe Linux.

Follow [trusted setup](../CONTRIBUTING.md#trusted-setup). Build the
[one-message filter](../examples/filter/main.blood) and run it in a disposable
environment. Run commands from the repository root.

```sh
make sdk-build
python3 -E -s -B tools/verify_edge.py --case environment --case forward
```

The second command supplies synthetic settings, generates a short-lived
certificate, starts a workload socket and binds `127.0.0.1:8883`. It checks
invalid settings, a failed trust request and successful forwarding to
`output1`. It sends bytes 0 through 255, checks every byte, both IDs, content
metadata, application properties and the output name, then acknowledges the
publication. A successful module exits only after its delivery event.

Use `make sdk-check` to run the complete suite including a fresh Git
consumer. Allow about ten minutes for the reconnect and timeout scenarios.
The harness removes its temporary socket, certificate and child processes.
It keeps a redacted JSON file per run under `dist/verification/`. Check the
printed file's revision, dirty flag, binary hashes, timeouts, elapsed times,
workload counts, negotiated TLS versions, packet IDs, DUP flags and outcome.
A selected subset is evidence for those cases alone. The test peer never
routes messages. See the [verification procedure](../.agents/skills/verify-azure-iot-sdk-blood/SKILL.md).

The short workload stall checks print a separate JSON record to stdout.
To include the two real silent-peer timeouts, run
`python3 -E -s -B tools/check_stalls.py --timeouts` after building.
Save that output separately from the protocol record.

## Use as a Git dependency

For a public commit, follow the [first-run guide](quickstart.md) and
[install the package and matching adapter](install.md) into a user-owned prefix. The following local workflow is for testing an
unpublished checkout.

Run `make setup-blood setup-native doctor` in a trusted checkout at the exact
commit to consume. This prepares the native archive. Use a fresh directory
outside the repository. This example uses a committed local Git checkout so
it also works before publication. For a shared lockfile use a reachable Git
URL at the same revision in place of the local URL.

```sh
sdk=$(pwd)
rev=$(git rev-parse HEAD)
repo=$(python3 -c 'import pathlib; print(pathlib.Path.cwd().as_uri())')
export LIBRARY_PATH="$sdk/dist/native/lib"
export BLOOD_TOOLCHAIN=local
blood="$HOME/.blood/toolchains/v0.0.30/blood"
work=$(mktemp -d)
cd "$work"
"$blood" new filter
cd filter
cp "$sdk/examples/filter/main.blood" main.blood
"$blood" pkg add "$repo" --rev "$rev" --path lib --name azure_iot --caps Env --allow-ffi
"$blood" pkg lock
"$blood" pkg fetch
"$blood" pkg fetch --offline
"$blood" check --frozen
"$blood" lint --frozen
"$blood" build --release --frozen -o "$work/filter-app"
cd "$sdk"
python3 -E -s -B tools/verify_edge.py --filter "$work/filter-app" --case forward
```

Keep the application manifest and lock together. The [.Env and FFI grants](../examples/filter/package.blood)
allow the library to read process configuration and call the local native
archive. Native code can access the process, workload socket and network.
Inspect both the Git revision and the archive source before granting it.
No callback grant, headers, handwritten C or system-wide SDK install is needed
by the application. Rebuild the archive when changing the checkout or SDK
revision. Use the same Clang and LLD pair as [the doctor](toolchain.md).

## Opening and polling

Provide `std.sys.Host` and `azure_iot.Edge` at the application boundary.
`azure_iot.from_environment()` returns a linear `ModuleClient`. Pass
`azure_iot.Options { receive_inputs: true, watch_twin: true }` to opt into
inputs and unsolicited twin events. Add `receive_methods: true` for direct
methods. All three are off by default. There is no
callback thread.

| Required environment value | Accepted form |
| --- | --- |
| `IOTEDGE_IOTHUBHOSTNAME` | Dotted ASCII host name up to 253 bytes |
| `IOTEDGE_GATEWAYHOSTNAME` | Gateway host, including single labels or IPv4. No scheme or port |
| `IOTEDGE_DEVICEID`, `IOTEDGE_MODULEID`, `IOTEDGE_MODULEGENERATIONID` | 1–128 ASCII letters, digits, `-._~`. Exclude `.` and `..` |
| `IOTEDGE_AUTHSCHEME` | Exactly `sasToken` |
| `IOTEDGE_WORKLOADURI` | `unix:///absolute/path` with a socket path up to 107 bytes and no ASCII controls, query or fragment |

The client uses workload API `2018-06-28` for the trust bundle and signing,
even if `IOTEDGE_APIVERSION` differs. It rejects `EdgeHubConnectionString`
and `IotHubConnectionString` when present. Keep the process environment
unchanged for the session. A mismatch between a Blood environment layer and
the process fails with `EnvironmentChanged`. Local configuration errors
report variable names without values. `Busy` means another client owns the
native state. `WorkloadUnavailable` covers failure of the native environment
constructor, including trust retrieval.

A successful constructor has not yet connected. Use `client.poll()` regularly.
It returns one owned event or `.None`. It serves queued events first, otherwise
advances HTTPS and the MQTT backend. While disconnected, the first MQTT step runs
immediately and subsequent steps are spaced at least 100 ms apart to limit
workload requests. The adapter never sleeps to enforce this interval.
The example waits 5 ms after an idle step and
checks a 15 s caller deadline between steps. Workload calls may block inside
construction or a poll for about a minute each. A failed sign can be retried
without a connection event. See [timing](architecture.md#timing-and-recovery)
and [workload stalls and process supervision](architecture.md#workload-stalls-and-process-supervision)
for measured delays and recovery when the owner cannot run.

On `Connected` the MQTT handshake succeeded. Subscription readiness is
separate. On `Disconnected { reason }` the transport may reconnect as polling
continues. `retry` defaults to `.ExponentialWithJitter`. `.None` disables
transport retries after the initial connection attempt. Signing can fail
before that attempt, so continued polling can retry signing under either
policy. `retry_seconds`
defaults to zero for no overall retry limit and accepts up to 4294967295.
`connect_seconds` bounds the backend CONNACK wait, defaults to 30 and
accepts 1–65535. Neither is an end-to-end send timeout.

## Tested size boundaries

After `make sdk-build`, run
`python3 -E -s -B tools/verify_edge.py --case invoke-boundaries --case input-boundaries`.
The [consumer](../tests/module/boundaries.blood) and local peers test
one below, at and one above each boundary in bytes or items. Outbound
validation failures leave the next ID and both budgets unchanged. Once
an operation is accepted, its result releases its slot and byte reservation.

| Local limit | Maximum | First value above the maximum |
| --- | ---: | --- |
| Telemetry body plus framed metadata | 262144 | `TooLarge`. On the default output an otherwise empty frame costs five bytes. |
| Framed send metadata | 16384 | `TooLarge`. With only property `v`, its value can use 16376 bytes. |
| Application properties | 64 | `TooLarge` on send. Empty values still cost a terminator. |
| Named output | 128 | `InvalidOutput`. An empty name also fails. Use `send` for the default. |
| Input body, metadata, property count | 262144, 16384, 64 | Any excess latched `Overflow`, withheld PUBACK and required reopening. |
| Reported patch or GET result | 131072 | `TooLarge` for a patch. An oversized reply completed the GET with `TwinFailed`. |
| Watched desired patch | 131072 | `Overflow` requires closing and reopening for a new snapshot. |
| Method name for invocation or receipt | 100, 128 | `InvalidMethodName` on invocation. The receiver answered 400. |
| Method JSON, either direction | 131072 | `TooLarge` for an argument or reply. The receiver answered 413 for an oversized argument. An oversized result produced `MethodFailed` with `InvalidResponse`. |
| Complete HTTPS response body | 132096 | `InvalidResponse` even for a small result with too much surrounding whitespace. |

JSON limits count the original UTF-8, including quotes and escape sequences.
A 245760-byte body with all 16384 framed metadata bytes fits exactly.
One more body byte fails locally. The synthetic gateway also rejects a
locally accepted 131072-byte method argument with HTTP 413. This returns
`MethodFailed` with `Gateway { status: 413 }`, frees its reservation and
allows another call. The invocation reservation includes the target path, serialized request and
132096 bytes for the response. The inbound reply tests correct invalid or
oversized replies before using the same token. The input tests see PUBACK
for the two accepted values, then recover by reopening a client.

These are SDK and synthetic peer observations. For example, the 16376
percent signs in a single accepted property value occupied 49128 bytes
in its encoded MQTT topic. Neither the local frame nor a loopback PUBACK
predicts a particular Edge Hub route or upstream admission.
[IoT Hub quotas](https://learn.microsoft.com/en-us/azure/iot-hub/iot-hub-devguide-quotas-throttling)
separately list 256 KB for device-to-cloud messages, 128 KB per direct
method request and response, and 32 KB each for desired and reported
properties, with a 4 KB individual property limit on twins. A locally
accepted patch can exceed the resulting service-side twin budget.

## Messages and capacity

A `Message` contains an owned `Vec<u8>` body. Optional `message_id`,
`correlation_id`, `content_type` and `content_encoding` are strings.
An empty system field is omitted. Application `properties` are a vector of
`Property { key, value }`. Use printable ASCII, unique case-sensitive
nonempty keys and no leading `$` in a key. Values can be empty on output.
The C decoder skips empty input values and merges duplicate keys before
Blood receives them. Source IDs are receive-only. Their absence is an empty
string. Other system properties and raw MQTT topic spelling are outside the
round-trip contract.

- `client.send(message)` selects the default output. `client.send_to_output(name, message)`
  takes a name using the same safe characters and length as a module ID.
  An accepted call copies its data and returns a session-local `OperationId`.
- Use `Event.Delivery { id, outcome }` to match the result. `Acknowledged`
  means peer PUBACK, `TimedOut` means the backend gave up waiting and
  `Failed` covers other terminal failures. A timeout can follow successful
  receipt at the peer. Choose an application message ID for deduplication.
- `Event.Input { name, source_device, source_module, message }` is already
  admitted. Opting in accepts **all** routed inputs, including names the
  application ignores. The adapter acknowledges a QoS 1 input after copying
  it into volatile memory. A crash or forwarding error can then lose it.
  Use the one-shot example only with a single test input.

| Budget | Default | Accepted range |
| --- | --- | --- |
| `max_pending`, `max_incoming` | 32 each | 1–1024 each |
| `max_pending_bytes`, `max_incoming_bytes` | 1 MiB each | 1 byte–64 MiB each |

The outgoing budget counts body bytes plus NUL-terminated output, four system
fields and key/value pairs. A report reserves its patch length, a GET reserves
128 KiB for its result. `pending()` and `pending_bytes()` include completed
operations until polled. `TooLarge` means an item cannot fit. `Backpressure`
means capacity is reserved. No ID is consumed on either failure. A send
allows at most 256 KiB including the local framing, 16 KiB metadata and 64
properties. These limits do not guarantee acceptance by the service or bound
all memory used by the native SDK, TLS, decoding or caller-owned copies.

The incoming budget covers inputs, connection events, methods and unsolicited twins.
Inputs allow a 256 KiB body plus 16 KiB metadata including name and source.
An uncopyable input or exhausted receive budget latches `Overflow`. The
adapter withholds the input PUBACK and refuses later inputs on that
connection. Drain already copied results and close. Further valid submissions
fail with `ReopenRequired` even when the pending budget is full. In the
[isolated routing test](routing.md), Edge Hub 1.6.8 redelivered a refused
input after the filter reopened with more capacity. Applications cannot
rely on redelivery or its timing. Separate reserved operation slots allow
terminal results to survive pressure on incoming events.

## Receive direct methods

Enable `receive_methods` at construction. The [method server](../examples/methods/main.blood)
runs a single event loop. A request owns its name and original UTF-8 JSON
payload. Match the name and call `respond` on the same client. For example,
inside the event match you can implement echo with a fallback.

```blood
.Method { request } => {
    match request.name {
        "echo" => client.respond(request, 200, request.payload)?,
        _ => client.respond(request, 404, r#"{"error":"unknown method"}"#)?,
    }
},
```

A handler can save the request and continue polling. The adapter keeps the
correlation token private, so concurrent requests can complete in any order.
Call `std.json.decode<T>` to read a typed argument and `std.json.encode` to
build a result. Pass one JSON value up to 128 KiB, including quotes for a
string. Both request and response validation accept up to 128 nested JSON
containers. The default response body is `null`. A nonnegative `i32` is an
application status, independent of the HTTP result seen by a service caller.

- Bad response status, malformed JSON and oversized payloads return
  `InvalidMethodStatus`, `InvalidMethodPayload` and `TooLarge` respectively.
  Correct the request's response and try again before expiry.
- One transport attempt consumes the token even on `NativeFailure`. Success
  means submission to MQTT at QoS 0. There is no delivery event. Duplicate,
  expired, disconnected and previous-client tokens return `MethodExpired`.
- The local deadline runs from receipt, defaults to 30 seconds and accepts
  1–300 via `method_timeout_seconds`. Poll regularly. Expiry is checked on
  poll and reply, with a best-effort 504. Close and disconnect invalidate
  pending requests with a best-effort 503. An unread call in a close report
  can no longer be answered. The caller may have timed out earlier.
- Names use the module ID subset. The adapter rejects bad names or invalid
  JSON with 400 and payloads over 128 KiB with 413. Queued names and bodies
  count toward incoming capacity. `max_incoming` also limits outstanding
  replies after polling. Excess requests receive 429 without closing the
  session. These replies are best effort. Inbound requests do not use the
  outgoing operation ledger.
- An opted-out client never subscribes to methods. If the broker restores a
  previous subscription, stale calls receive a best-effort 404 without a
  Blood event.

After `make sdk-build`, run
`python3 -E -s -B tools/verify_edge.py --case methods --case method-limits --case method-reconnect --case method-opt-out --case method-timeout`
to exercise the example and its failure cases using only local fixtures.

## Invoke a direct method

Use synthetic arguments only. The example prints status and suppresses non-null
reply data. See [diagnostics and operator responsibilities](trust.md).

Use the [caller example](../examples/invoke/main.blood) inside an Edge module.
The same client can receive and invoke methods. Calling requires no input or
method subscription. Pass the target as a named variant to keep the device
and module IDs distinct.

```blood
let id = client.invoke(.Module { device: "gateway", module: "worker" },
                       "double", "21")?
let reading = client.invoke(.Device { device: "sensor" }, "getReading")?
```

Both calls return immediately after local acceptance. Save each ID and
keep polling. Results can arrive in either order, interleaved with events
such as an incoming method or telemetry acknowledgment. Match by ID.

| Event | Meaning |
| --- | --- |
| `MethodResult { id, status, payload }` | The gateway returned a method response. The target chooses its status. The payload is the returned JSON value as text, suitable for `std.json.decode<T>`. |
| `MethodFailed { id, reason: .Gateway { status } }` | The gateway returned an HTTP error, for example 401 for authorization or 404 for a disconnected target. |
| `MethodFailed { id, reason: .Workload }` | The local workload failed to provide trust or a signature. |
| `MethodFailed { id, reason: .Transport }` | The exchange failed, including DNS, connection or TLS errors. |
| `MethodFailed { id, reason: .TimedOut }` | A local timeout expired. The target might already have acted. |
| `MethodFailed { id, reason: .InvalidResponse }` | The gateway response was malformed or exceeded the response budget. |

For example, an application rejecting an unknown method with 404 produces
`MethodResult`. A missing target returning HTTP 404 produces `MethodFailed`.
The SDK sends no automatic retry. Plan for uncertain outcomes before
repeating a call. Close cancels outstanding exchanges and returns their IDs
in `unconfirmed` with operation `.Invoke`. Completed, unread events stay in
`unread`.

- Targets must be reachable through the local Edge Hub. IDs use the same
  subset as the environment. The module field also accepts `$edgeAgent`
  and `$edgeHub`. A system module connected directly to the cloud can be
  unavailable locally. Invalid IDs return `InvalidTarget`.
- Names use the module ID subset up to 100 bytes. A bad name returns
  `InvalidMethodName`. The argument defaults to `{}`. Supply a single JSON
  value up to 128 KiB and 128 nested containers. Use `std.json.encode` to
  pass a string or structured value. The gateway can reserialize values
  and apply stricter limits. An invalid argument returns
  `InvalidMethodPayload` or `TooLarge`.
- Each accepted call reserves one pending slot plus its target path, request
  envelope and 129 KiB for the response envelope. Results allow up to 128 KiB
  of payload. The default byte budget fits seven small outstanding calls.
  TLS state and workload responses are outside this accounting.

The last parameter is an optional `azure_iot.InvokeOptions`. Invalid settings
return `InvalidOptions` before accepting the call.

| Option | Default | Meaning |
| --- | --- | --- |
| `connect_seconds` | 0 | Ask the gateway to wait 0–300 s for the target to connect. |
| `response_seconds` | 30 | Ask it to wait 5–300 s for the response. |
| `deadline_seconds` | 0 | Local deadline of 1–660 s from submission. Zero allows the sum of both gateway waits plus 5 s. |
| `gateway_port` | 443 | HTTPS port 1–65535 on the configured gateway. |

The local deadline includes workload calls, TLS and HTTP. Each connection
attempt is limited to five seconds or the remaining budget, whichever is
shorter. Deadlines are checked when polling. A slow MQTT workload operation
can still delay the next poll. Invocation does not wait for an MQTT reconnect.

For a local replay, run `make sdk-build` and then
`python3 -E -s -B tools/verify_edge.py --case invoke --case invoke-failures --case invoke-close --case invoke-paused`.
The HTTPS peer uses disposable credentials and a loopback port.

## Twins

`client.get_twin()` requests a full document. `watch_twin` opts into the
backend's initial snapshot and subsequent desired updates. The pinned C
transport can subscribe to desired patches and issue an extra GET when
setting up replies for a manual read or report. With watching off, the
application receives only its requested results. Match `Event.Twin`
or `TwinFailed` by `id`. Unsolicited updates use `.None`. The C GET callback
provides data without an HTTP status. An empty, malformed, oversized or
unversioned GET response yields `TwinFailed`. A parseable versioned snapshot
alone cannot establish freshness.

Read `TwinUpdate.json` as the original UTF-8 document up to 128 KiB.
`kind` distinguishes a full document from a desired patch. `version` comes
from `desired.$version` for a snapshot and `$version` for a patch.
`previous_version` is the last observed high-water mark.

| `sequence` | Application action |
| --- | --- |
| `Snapshot` | Replace the baseline with the desired snapshot. |
| `Next` | Apply the next consecutive patch. |
| `Stale` | Ignore an old snapshot or a repeated or older patch. |
| `Gap` | Stop incremental application and request a full twin. |

A disconnect or invalid update invalidates the baseline. The SDK does not
merge JSON or persist versions. `client.report(patch)` accepts a JSON object
up to 128 KiB. Check `Event.Reported { id, status }` for the correlated
backend status. Treat a 2xx result as success and inspect all others.

### Interrupted twin operations

A disconnect invalidates the version baseline. It does not by itself
release a pending GET or report. Keep polling and match the original ID,
including across a fresh or resumed session. A delayed response may
complete that request. Ignore a stale snapshot even when its ID matches.
A newer patch received before a valid baseline is a gap, even if its
version is consecutive. Repeated or older patches are stale. Request a fresh snapshot before applying more patches.

With the pinned MQTT backend and regular polling, the
[GET and report deadlines](https://github.com/Azure/azure-iot-sdk-c/blob/97cb2a98767a101d7bfeb51436bd838727d7eef1/iothub_client/src/iothubtransport_mqtt_common.c#L1233-L1267)
are 60 and 300 seconds. The observed outcomes are `TwinFailed` for the
read and `Reported` with status 408 for the report. A 408 alone cannot
identify its source or prove the earlier patch was never applied. Check
current state before retrying. The timers run inside the backend. A stalled poll or work queued before transmission can
delay completion. Closing first can leave either ID in `unconfirmed`.
See the [fault and timeout replay](../.agents/skills/verify-azure-iot-sdk-blood/SKILL.md#interrupted-twins).

## Shutdown

The [long-running worker](../examples/worker/README.md) applies a threshold,
reports changes, handles a full send queue and drains on a control input.

Stop submitting work and poll until `pending() == 0` or the application's
deadline expires. Call `azure_iot.close(move client)` exactly once. It returns
a `CloseReport` with `unread` owned events, `unconfirmed` reservations
(ID, operation and bytes) and an optional event decoding `error`. An
unconfirmed send may have arrived. Destruction callbacks do not establish
delivery. `azure_iot.close_quiet(move client)` deliberately discards the
report and suits a deferred cleanup path. See the
[black-box consumer](../tests/module/main.blood) for error paths and
correlation across reconnects.

## Public signatures

The [SDK check](../tools/check_sdk.py) compares this listing with Blood's
public signature map. Data fields and defaults are described above. To
review an intentional change, inspect `dist/azure_iot.sig` and update the
listing and behavior together.

```text
impl Eq for azure_iot.ConnectionReason
impl Eq for azure_iot.Delivery
impl Eq for azure_iot.Error
impl Eq for azure_iot.MethodFailure
impl Eq for azure_iot.Operation
impl Eq for azure_iot.OperationId
impl Eq for azure_iot.Pending
impl Eq for azure_iot.Retry
impl Eq for azure_iot.Sequence
impl Eq for azure_iot.TwinKind
impl Show for azure_iot.ConnectionReason
impl Show for azure_iot.Delivery
impl Show for azure_iot.Error
impl Show for azure_iot.MethodFailure
impl Show for azure_iot.Operation
impl Show for azure_iot.OperationId
impl Show for azure_iot.Pending
impl Show for azure_iot.Retry
impl Show for azure_iot.Sequence
impl Show for azure_iot.TwinKind
pub bundle azure_iot.Edge
pub enum azure_iot.ConnectionReason
pub enum azure_iot.Delivery
pub enum azure_iot.Error
pub enum azure_iot.Event
pub enum azure_iot.MethodFailure
pub enum azure_iot.MethodTarget
pub enum azure_iot.Operation
pub enum azure_iot.Retry
pub enum azure_iot.Sequence
pub enum azure_iot.TwinKind
pub fn azure_iot.ModuleClient.get_twin(mut client: ModuleClient) -> OperationId needs { Edge } fails { Error }
pub fn azure_iot.ModuleClient.invoke(mut client: ModuleClient, target: MethodTarget, name: str, payload: str = "{}", options: InvokeOptions = InvokeOptions {}) -> OperationId needs { Edge } fails { Error }
pub fn azure_iot.ModuleClient.pending(client: ModuleClient) -> u64
pub fn azure_iot.ModuleClient.pending_bytes(client: ModuleClient) -> u64
pub fn azure_iot.ModuleClient.poll(mut client: ModuleClient) -> Option<Event> needs { Edge } fails { Error }
pub fn azure_iot.ModuleClient.report(mut client: ModuleClient, patch: str) -> OperationId needs { Edge } fails { Error }
pub fn azure_iot.ModuleClient.respond(mut client: ModuleClient, request: MethodRequest, status: i32, payload: str = "null") needs { Edge } fails { Error }
pub fn azure_iot.ModuleClient.send(mut client: ModuleClient, message: Message) -> OperationId needs { Edge } fails { Error }
pub fn azure_iot.ModuleClient.send_to_output(mut client: ModuleClient, output: str, message: Message) -> OperationId needs { Edge } fails { Error }
pub fn azure_iot.OperationId.number(id: OperationId) -> u64
pub fn azure_iot.close(move client: ModuleClient) -> CloseReport needs { Edge }
pub fn azure_iot.close_quiet(move client: ModuleClient) needs { Edge }
pub fn azure_iot.from_environment(options: Options = Options {}) -> ModuleClient needs { Edge, std.sys.Env } fails { Error }
pub linear struct azure_iot.ModuleClient
pub struct azure_iot.CloseReport
pub struct azure_iot.InvokeOptions
pub struct azure_iot.Message
pub struct azure_iot.MethodRequest
pub struct azure_iot.OperationId
pub struct azure_iot.Options
pub struct azure_iot.Pending
pub struct azure_iot.Property
pub struct azure_iot.TwinUpdate
```
