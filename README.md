# Azure IoT SDK for Blood

[Build your first module](docs/quickstart.md) · [Develop on Windows AMD64](docs/windows.md) · [v0.1.0 release notes](CHANGELOG.md)

Build an Azure IoT Edge module in Blood. This independent community project
is unaffiliated with Microsoft. The [v0.1.0 support contract](docs/compatibility.md#v010-support-contract)
targets Blood 0.0.30 on Linux AMD64 with IoT Edge 1.6 workload identity.
It supports one active module client per process over the Azure IoT C SDK.

A single application loop can receive binary messages, send on a named or
default output, follow connection and delivery events, read a module twin,
report properties, [answer direct methods](examples/methods/main.blood) and
[invoke a method on a device or module](examples/invoke/main.blood).
The client uses the Edge workload socket, MQTT over TLS/TCP and HTTPS.
Applications need no C source.

## Try the local module

On **Windows AMD64**, follow the [Windows setup guide](docs/windows.md).
From a trusted checkout in PowerShell, run the following commands to build
native executables and test them against local peers.

```powershell
.\tools\windows.ps1 setup
.\tools\windows.ps1 verify
```

On **Linux AMD64**, from a trusted checkout or unpacked source archive with the
[build prerequisites](CONTRIBUTING.md#trusted-setup), run these commands in
order. Setup uses Git to fetch the native sources. You can leave the SDK
archive as extracted.

```sh
make setup-blood setup-native doctor
make sdk-build
python3 -E -s -B tools/verify_edge.py --case environment --case forward
```

Open the printed JSON record under `dist/verification/`. In a checkout,
`source` is `git` and the record includes the current commit and Git dirty
flag. In an archive, `source` is `export` and both `head` and `dirty` are
`null`, even inside another checkout. The per-case SHA-256 identifies the
binary that ran. Check the archive's origin separately. Contributor checks
such as `make check` and hook setup require a Git checkout.

The [Blood example](examples/filter/main.blood) forwards a binary message
from `input1` to `output1`. The disposable local peer checks the bytes and
metadata and acknowledges the output. The harness supplies synthetic
settings, needs a free `127.0.0.1:8883` and uses no Azure resources.
`make sdk-check` also tests a fresh Git consumer, backpressure, twins,
reconnect and unconfirmed shutdown.

**Evidence boundary.** Local checks use synthetic peers. Input is acknowledged when copied into memory. A peer PUBACK
does not prove routed delivery or cloud ingestion. In the separate
[Edge Hub 1.6.8 routing test](docs/routing.md), an independent sink
observed default and named outputs. A Linux AMD64 VM run on
Edge Hub 1.6.8 verified incoming direct methods, including out-of-order
answers, overload and expiry. On that gateway a Blood caller also invoked a
second module and a temporary MQTT device. The [API guide](docs/client.md#invoke-a-direct-method)
explains how to distinguish method statuses from gateway failures.

[Use the package](docs/client.md) · [Compatibility](docs/compatibility.md) · [Design](docs/architecture.md) · [All docs](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Get help](SECURITY.md#get-help) · [Supported versions](SECURITY.md#supported-versions) · [Security](SECURITY.md#report-privately)

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Native
dependencies retain their upstream licenses.
