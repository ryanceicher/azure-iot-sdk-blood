# First run with azure_iot 0.1.0

**Unreleased.** There is no v0.1.0 download or authorized signing key yet.
To try the proposed API now, use a reviewed public development commit that
contains the [installer](../tools/install_adapter.py) and start at
[Build your first module](#build-your-first-module). You need no Azure
account, device credentials, cloud connection or Edge installation.

## Verify a future release

Start at the [project releases](https://github.com/ryanceicher/azure-iot-sdk-blood/releases).
Require an approved v0.1.0 entry with the full reviewed commit. Obtain
the maintainer's allowed-signers file through an independently trusted
channel. A key downloaded with an unverified bundle cannot establish who
published it. Stop if the key or commit is unavailable, the project differs,
or any verification step fails.

Download the project-built `azure_iot-0.1.0-source.tar.gz`, `manifest.json`,
`verify_bundle.py`, `SHA256SUMS` and `SHA256SUMS.sig` into an empty directory.
GitHub's automatic source archives have a different file list and digests.
Use OpenSSH with signature verification, GNU coreutils and `cmp`.
Set `allowed` to the trusted signers file. From the independently
authenticated release record set `rev` to the full commit and
`expected_sums` and `expected_sig` to the lowercase SHA-256 digests of
`SHA256SUMS` and `SHA256SUMS.sig`. Stop if any value is unavailable.

```sh
set -eu
test "$(sha256sum SHA256SUMS.sig)" = "$expected_sig  SHA256SUMS.sig"
ssh-keygen -Y verify -f "$allowed" -I ryanceicher/azure-iot-sdk-blood \
  -n azure-iot-sdk-blood-release -s SHA256SUMS.sig <SHA256SUMS
test "$(sha256sum SHA256SUMS)" = "$expected_sums  SHA256SUMS"
(
  list=$(mktemp)
  trap 'rm -f -- "$list"' EXIT
  sha256sum azure_iot-0.1.0-source.tar.gz manifest.json verify_bundle.py >"$list"
  cmp "$list" SHA256SUMS
)
sha256sum --strict --check SHA256SUMS
python3 -I -B verify_bundle.py --tag v0.1.0 --revision "$rev"
```

The comparison requires all three exact filenames and digests before
running downloaded code. The archive is for inspection and the local smoke
test in the [README](../README.md#try-the-local-module). To pin a public
Git dependency and install the matching archive, use the same reviewed
commit in a clean checkout as described below.

## Build your first module

Use Linux AMD64 with x86-64-v3, glibc 2.27 or later for the compiler,
Python 3.11–3.14, Git 2.42 or later, GNU Make and the
[native build prerequisites](../CONTRIBUTING.md#trusted-setup). Ubuntu
24.04 with matching Clang and LLD 18 is one setup. You need network
access for the initial downloads and a free loopback TCP port 8883.

1. In a fresh shell, follow [Prepare the adapter](install.md#prepare-the-adapter).
   Enter the reviewed 40-character commit. The installer builds a private
   ABI v3 archive and records its revision and SHA-256. Keep the shell open.
2. Run [Create a consumer](install.md#create-a-consumer). This makes a
   separate application from the [one-message filter](../examples/filter/main.blood).
   The dependency uses the public Git URL at that same commit and the
   package path `lib`. Review the code before granting `--caps Env` to read
   environment variables and `--allow-ffi` to call native code.
3. Expect `Passed forward (1 MQTT sessions, …s)` and a JSON record under
   `$work/sdk/dist/verification/`. The peer supplied a 256-byte input on
   `input1`, checked the bytes and properties on `output1` and sent a
   matching acknowledgment. A running module by itself waits for an input.
   Keep `package.blood` and `package.lock` with the application.

## Diagnose the first failure

| Symptom | Recovery |
| --- | --- |
| Missing or symlinked `libazure_iot_edge_v3.a`, or a linker error | Check the installer revision and run the installed checker from the consumer. Set `LIBRARY_PATH` only from its successful output. For a damaged install use a fresh prefix, then rebuild. |
| Requires Linux AMD64, ABI or target mismatch, or an illegal instruction | Check `uname -m`, CPU features and the loader. Use a supported native host. Install the archive for the exact commit and rebuild there. Renaming a library cannot change its ABI. |
| `Error.MissingEnvironment` or `Error.InvalidEnvironment` | The filter expects the runtime's stable module environment and workload socket. Use the local harness below or fix the module's deployment. Do not supply a connection string. |
| No matching PUBACK while a send is in flight | Keep polling the open client while its deadline permits. Inspect connectivity and pending IDs, then drain and close. |
| The filter prints `Delivery unconfirmed` and exits 2 | The filter has already closed its client. The peer may have received the message. Check the receiver and deduplicate by stable message ID before retrying with a fresh client. |

For a repeatable recovery check continue in the same shell **before**
moving the SDK aside for the offline rebuild. The harness rejects bad
configuration, withholds one PUBACK from the scenario application, then
runs the outside filter with a working peer. Expect `Passed environment`,
`Passed lost-ack` and `Passed forward`. The middle success means the
unconfirmed send was detected.

```sh
set -eu
(
  cd "$work/sdk"
  unset LIBRARY_PATH
  make setup-native sdk-build
  python3 -E -s -B tools/verify_edge.py --filter "$work/filter-app" \
    --case environment --case lost-ack --case forward
)
```

For a [public issue](https://github.com/ryanceicher/azure-iot-sdk-blood/issues/new/choose)
include the revision, platform, toolchain versions, failing step, error
variant, counts and a minimal synthetic example. Remove machine paths,
identities, socket addresses, raw diagnostics, credentials, payloads,
certificates and signatures. Use [private reporting](../SECURITY.md#report-privately)
for suspected vulnerabilities.

## Keep running

Study the [long-running worker](https://github.com/ryanceicher/azure-iot-sdk-blood/blob/90a563fa59f01f9035dca38656c1bae1d39e8775/examples/worker/README.md)
for polling, backpressure and shutdown. For optional deployment, start
with the [module image](https://github.com/ryanceicher/azure-iot-sdk-blood/blob/72213070f277f49e65866d74918783fef40e10c6/docs/container.md)
and [isolated gateway procedure](https://github.com/ryanceicher/azure-iot-sdk-blood/blob/d74f3813d3ab0e0307a4573e72fddcce38478458/docs/acceptance.md).
These links identify the tested development examples. Use one consistent
revision when building. Read the [client guide](client.md) and
[delivery limits](compatibility.md) before relying on the results.
