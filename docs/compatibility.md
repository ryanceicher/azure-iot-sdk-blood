# ModuleClient compatibility

This project targets module identities on [IoT Edge 1.6 LTS](https://learn.microsoft.com/en-us/azure/iot-edge/support).
[Edge Hub 1.6.8](https://github.com/Azure/iotedge/blob/1.6.8/doc/edgehub-api.md)
is the protocol reference. The fixture simulates selected exchanges. No
Edge runtime, route, device or Azure account participates in these checks.

The comparison uses the `net8.0` asset in
[Microsoft.Azure.Devices.Client 1.43.0](https://www.nuget.org/packages/Microsoft.Azure.Devices.Client/1.43.0).
Line numbers below refer to [ModuleClient.cs at a1b4c00](https://github.com/Azure/azure-iot-sdk-csharp/blob/a1b4c00c3b8c47967fdafce90be8c53d62b5d16b/iothub/device/src/ModuleClient.cs).
The source has 54 public method declarations across 21 names plus three
properties. `DisposeAsync` is conditional and absent on `net472` and
`netstandard2.0`. The inventory groups overloads by observable behavior.
Paired operations have versions with and without a cancellation token.
A supplied token replaces the client's operation timeout for cancellation.
An interrupted wait can leave work in flight in either implementation.

## Transport and evidence

The C# [environment constructor](https://github.com/Azure/azure-iot-sdk-csharp/blob/a1b4c00c3b8c47967fdafce90be8c53d62b5d16b/iothub/device/src/ModuleClient.cs#L198-L223)
defaults to AMQP. Both [transport families](https://github.com/Azure/azure-iot-sdk-csharp/blob/a1b4c00c3b8c47967fdafce90be8c53d62b5d16b/iothub/device/src/TransportType.cs)
can fall back from TCP to WebSockets. Blood uses MQTT over TLS/TCP for the session.
The harness records it after validating MQTT CONNECT. Method invocation
also uses a separate HTTPS endpoint. The harness records connection
attempts, request counts and negotiated TLS versions for this endpoint.
A failed handshake or local-only test can legitimately have no observation.

| C# selection | Blood observation or gap |
| --- | --- |
| `Mqtt_Tcp_Only` | Local MQTT 3.1.1 on TLS/TCP 8883. No fallback. |
| `Mqtt_WebSocket_Only` | Unverified. The C WebSocket adapter lacks module input support. |
| `Amqp_Tcp_Only` | Unverified. The C environment constructor requires MQTT. |
| `Amqp_WebSocket_Only` | Unverified. Same constructor limit and no module input implementation. |
| `Http1` | Unverified as a session transport. HTTPS is used only for direct method invocation. |

In a separate one-message comparison, the .NET 10 host loaded the pinned
`net8.0` asset. `CreateFromEnvironmentAsync(Mqtt_Tcp_Only)`, `OpenAsync`
and an `input1` handler forwarded the same 256 bytes and correlation ID to
`output1`. The handler awaited the send and returned `Completed`. The peer
observed MQTT 3.1.1 on TLS 1.3 and the input PUBACK **after** it acknowledged
the output. The C# username began with the gateway host. The C adapter uses
the hub host as in the [Edge Hub CONNECT example](https://github.com/Azure/iotedge/blob/1.6.8/doc/edgehub-api.md#L124-L141)
and acknowledges input upon copying it. Both used the hub for signature
scope. This one-off comparison used a synthetic signer and separate test
trust store. The automated checks below exercise Blood alone.

`simulated` covers only the particular Blood behavior described and named
local cases. `unverified` means deferred or outside the interface. The
[validator](../tools/compatibility.py) checks that the referenced results
passed in the current `make sdk-check` invocation. Tests do not establish
that all C# overloads or exceptions are interchangeable.

## Member inventory

| Scenario | C# member | Lines | Reference behavior and limits | Blood behavior or reason for deferral | Evidence | Cases |
| --- | --- | --- | --- | --- | --- | --- |
| explicit | Create | 82, 95, 108, 122, 136, 151 | Auth method with optional gateway and default, selected or ordered transports. Invalid credentials can fail construction or open. | Workload owns the identity. Arbitrary credentials and gateway overrides deferred. | unverified | - |
| connection-string | CreateFromConnectionString | 163, 175, 187 | Parse credentials with default, selected or ordered transports. Bad strings fail. | Avoid unmanaged secrets and implicit fallbacks. | unverified | - |
| workload | CreateFromEnvironmentAsync | 198, 209, 220 | Default, selected or ordered transports. Connection string takes precedence over workload. Missing identity or bad trust can fail. | `from_environment` requires Unix SAS, rejects both fallback variables and separates local creation from connection. | simulated | environment, signer, signer-recovery, trust, hostname, forward |
| diagnostics | DiagnosticSamplingPercentage | 239 | Configure diagnostic sample rate. Invalid settings may fail. | No diagnostic injection or sampling implementation. | unverified | - |
| operation-timeout | OperationTimeoutInMilliseconds | 251 | Limit retries for tokenless operations. Token overloads use caller cancellation. | No equivalent global deadline. Workload calls can block. | unverified | - |
| product | ProductInfo | 260 | Attach application information. Invalid transport metadata can fail. | Native product identity retained. No custom field. | unverified | - |
| retry | SetRetryPolicy | 275 | Replace retry policy. Exhaustion can stop reconnection. | Set jitter or no retry at construction. Observe reconnect or retry expiry. No custom callback. | simulated | no-retry, restart |
| open | OpenAsync | 283, 291 | Establish a session, fail authentication or cancel. | `poll` drives the handshake. `Connected`, a refusal or a caller deadline are distinct. | simulated | forward, refused, stalled |
| close | CloseAsync | 297, 305 | Request close. A wait can be cancelled. | Caller drains or stops. `close` returns unread results and remaining uncertain IDs. | simulated | offline, lost-ack, timeout |
| complete | CompleteAsync | 313, 323, 331, 341 | Complete by lock token or message. MQTT QoS 1 requires ordered completion. QoS 0 disallows it. | No lock token after admission. The module callback settles synchronously. | unverified | - |
| abandon | AbandonAsync | 349, 359, 366, 376 | Abandon by token or message. MQTT throws `NotSupportedException`. | No manual settlement. Redelivery after overload is unknown. | unverified | - |
| send | SendEventAsync | 400, 425 | Send on default route. Fault or cancel on failure. | `send` returns an ID or an admission error. Match delivery, including timeout, by ID. | simulated | multiple, offline, timeout |
| batch | SendEventBatchAsync | 434, 445 | MQTT sends sequentially. Interruption can leave partial progress. | Use individual IDs. No batch or atomicity contract. | unverified | - |
| method | SetMethodHandlerAsync | 458, 471 | Register or replace named handler. Invocation needs a response in time. | Opt into method events, dispatch by name and respond once. Bounded reply lifetime, no handler registry. | simulated | methods, method-limits, method-reconnect, method-opt-out, method-timeout |
| default-method | SetMethodDefaultHandlerAsync | 484, 497 | Handle otherwise unmatched methods. Missing handler or late reply can fail. | Use a fallback match arm for unknown names. The example returns 404. | simulated | methods |
| status | SetConnectionStatusChangesHandler | 505 | Replace connection observer for stateful protocols. HTTP supplies no such events. | Poll owned connection events and reason codes. Queue exhaustion is terminal. | simulated | restart, refused |
| dispose | Dispose | 514 | Release resources. Subsequent operations can fail as disposed. | Consuming `close` and `close_quiet` permit reopening. A second live owner fails. | simulated | offline |
| async-dispose | DisposeAsync | 548 | Await disposal on supported targets. Cleanup may fail. | LL teardown is synchronous. No asynchronous disposal promise. | unverified | - |
| desired | SetDesiredPropertyUpdateCallbackAsync | 581, 597 | Subscribe to changes. Missed versions require reconciliation. | Opt in to snapshots and patches. Detect duplicate or skipped versions and request a fresh baseline. | simulated | twins |
| read | GetTwinAsync | 605, 614 | Fetch a twin or surface failure. Edge can supply cached data. | `get_twin` yields correlated `Twin` or `TwinFailed`. LL hides GET status. | simulated | twins, on-demand |
| report | UpdateReportedPropertiesAsync | 621, 631 | Patch reported state. Invalid data or service rejection can fail. | `report` requires a JSON object. A result carries the original ID and status, including 204 and 400. | simulated | twins, offline, on-demand |
| output | SendEventAsync | 661, 688 | Send to a named output. Service or transport failure can interrupt the wait. | `send_to_output` validates the name. A lost ACK leaves uncertainty. Reconnect can repeat a publish. | simulated | forward, lost-ack, restart |
| output-batch | SendEventBatchAsync | 703, 716 | Named batch. MQTT sends sequentially and can stop partway. | No aggregate result or atomic publish support. | unverified | - |
| input | SetInputMessageHandlerAsync | 729, 743 | Replace a handler for one input. Its response affects settlement. | `receive_inputs` enables all inputs. Match the name after bounded admission. Overflow stops further work. | simulated | forward, overflow |
| fallback | SetMessageHandlerAsync | 758, 772 | Register a fallback handler. Unmatched deliveries depend on registration. | Dispatch unrecognized names in the same event loop. No handler registry. | simulated | multiple |
| device-method | InvokeMethodAsync | 783, 796 | Request a device method. Connection or response may time out. | Invoke a device through Edge Hub with target waits and a local deadline. Close cancels pending calls. | simulated | invoke, invoke-failures, invoke-trust, invoke-hostname, invoke-sign, invoke-pem, invoke-trust-json, invoke-sign-json, invoke-digest, invoke-bundle, invoke-paused, invoke-close |
| module-method | InvokeMethodAsync | 809, 823 | Request a method on a device and module. Target can be unavailable. | Invoke a module by device and module ID while MQTT and another invocation progress. | simulated | invoke |

## Meaning of delivery

1. **Local acceptance** reserves count and byte capacity and returns a Blood operation ID. The stalled case demonstrates that this can precede CONNACK.
2. **Peer acknowledgement** is a corresponding QoS 1 PUBACK. The peer tests exercise delayed, wrong, missing, reversed and retried acknowledgements. Duplicates are possible.
3. **Routed delivery** needs an independent downstream observer and a real route. Unverified.
4. **Cloud ingestion** needs a separate, authorized cloud-side observation. Unverified.

The [C# MQTT completion code](https://github.com/Azure/azure-iot-sdk-csharp/blob/a1b4c00c3b8c47967fdafce90be8c53d62b5d16b/iothub/device/src/Transport/Mqtt/MqttTransportHandler.cs#L380-L432)
and [Edge Hub routing contract](https://github.com/Azure/iotedge/blob/1.6.8/doc/edgehub-api.md#L180-L198)
explain these distinctions. Compare the [Blood API and limits](client.md)
and [backend decision](architecture.md). Device provisioning, direct
cloud-to-device reception and file upload are outside
[the module scope](https://learn.microsoft.com/en-us/azure/iot-edge/module-development).
