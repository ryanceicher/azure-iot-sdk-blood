# Release notes

## v0.1.0

First **source** release of `azure_iot`, an independent community SDK for
Azure IoT Edge modules. Prebuilt binaries are not shipped; verify and build
from the signed source bundle or pinned Git revision. See the
[first-run guide](docs/quickstart.md) for verification, installation and a
loopback test without Azure.

### Scope

- Build with Blood 0.0.30 on Linux AMD64 with x86-64-v3. Install the ABI v3
  native adapter from the same full Git revision as the package. Relink
  after an upgrade. A host binary may require different libraries from a
  gateway image.
- Use a single owned `ModuleClient` per process. Poll for connection events,
  binary inputs, correlated delivery, desired twins, reported properties
  and direct methods. Invoke another module or device through Edge Hub.
  Application and gateway statuses are separate.
- Target Edge 1.6 SAS workload identity over a Unix socket, MQTT 3.1.1 over
  TLS/TCP and HTTPS for outbound method calls. The native backend uses
  Azure IoT C SDK 1.15.0 at `97cb2a98767a101d7bfeb51436bd838727d7eef1`.

### Evidence and known limitations

The local verifier uses synthetic workload and transport peers. A separate
Debian 12 AMD64 VM exercise on Edge Hub 1.6.8 observed inbound methods,
overload, expiry and outbound module and device calls. These development
observations do not certify a release candidate or establish cloud ingestion.

An input may be acknowledged before application processing. A crash can
lose it. An output PUBACK confirms peer receipt only. Retries can duplicate
messages. The SDK offers no durable queue, manual settlement or exactly-once
guarantee. Drain, close and reopen after receive overflow. Keep polling for
progress. Synchronous workload requests can stall construction or a poll.
Use a supervisor for hard stop limits. Incoming MQTT trust changes require
reopening the client.

This scope excludes device provisioning, a standalone device client,
other transports, full C# parity and a commercial support commitment.
Consult [compatibility](docs/compatibility.md), the [API guide](docs/client.md),
[public support](https://github.com/ryanceicher/azure-iot-sdk-blood/issues/new/choose) and [private security reporting](SECURITY.md#report-privately).
