# Azure IoT SDK for Blood

Build an Azure IoT Edge module in Blood. This independent community project
is unaffiliated with Microsoft. The first development version targets Blood
0.0.30 on Linux AMD64 and uses the Azure IoT C SDK behind a Blood API.

A single application loop can receive binary messages, send on a named or
default output, follow connection and delivery events, read a module twin,
report properties and [answer direct methods](examples/methods/main.blood).
The client uses the Edge workload socket and MQTT
over TLS/TCP. Applications need no C source.

## Try the local module

From a trusted checkout with the [build prerequisites](CONTRIBUTING.md#trusted-setup),
run the following commands in order.

```sh
make setup-blood setup-native doctor
make sdk-build
python3 -E -s -B tools/verify_edge.py --case environment --case forward
```

The [Blood example](examples/filter/main.blood) forwards a binary message
from `input1` to `output1`. The disposable local peer checks the bytes and
metadata and acknowledges the output. The harness supplies synthetic
settings, needs a free `127.0.0.1:8883` and uses no Azure resources.
`make sdk-check` also tests a fresh Git consumer, backpressure, twins,
reconnect and unconfirmed shutdown.

**Evidence boundary.** This is an unreleased SDK with local simulation
evidence. Input is acknowledged when copied into memory. A peer PUBACK
does not prove routed delivery or cloud ingestion. A separate Linux AMD64 VM run on
Edge Hub 1.6.8 verified incoming direct methods, including out-of-order
answers, overload and expiry. Outbound invocation and other transports
are outside this example.

[Use the package](docs/client.md) · [Compatibility](docs/compatibility.md) · [Design](docs/architecture.md) · [All docs](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Native
dependencies retain their upstream licenses.
