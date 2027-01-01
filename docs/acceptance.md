# Private Edge 1.6 acceptance

This opt-in release check runs Microsoft's Linux AMD64 Edge Agent and
Edge Hub 1.6.8 images. It exercises the [module image](container.md) on
a new internal Podman network. Ordinary PRs run only the offline guard tests.
Use [the protocol verifier](../.agents/skills/verify-azure-iot-sdk-blood/SKILL.md)
for simulated MQTT, workload and HTTPS failures.

## Set up an empty lab

Use a second disposable Linux AMD64 host or a fresh user with rootless
Podman and working user namespaces. Use an empty engine without valuable
images or credentials. The tested version is Podman 6.2.1 with the local
network backend. Reserve 10.143.238.0/24 for the lab. Install Python 3.11
or later, Git, tar and OpenSSL. Start from a clean, trusted checkout of the
reviewed SHA. Do not run a PR head you have not inspected. Fetch the
published runtime images by digest and allow the [build](../Containerfile)
to fetch its normal public inputs. No Azure account, enrollment, host
daemon socket, proxy, deployment name or connection string is needed.

```sh
set -eu
podman pull mcr.microsoft.com/azureiotedge-agent@sha256:47ad408a9b038eb84b6780c7a6b64fa811fe168e2c804cdc17f849834dc987f1
podman pull mcr.microsoft.com/azureiotedge-hub@sha256:00a2cf876fca8b401c3fe0b138c37844d0c46580052f72505ea419d174399bf6
mkdir -p dist/acceptance
python3 -E -s -B tools/check_acceptance.py >dist/acceptance/result.json
cat dist/acceptance/result.json
rc=0
python3 -E -s -B tools/check_acceptance.py --interrupt >dist/acceptance/stopped.json || rc=$?
test "$rc" -eq 130
cat dist/acceptance/stopped.json
```

[The runner](../tools/check_acceptance.py) exports the full commit and
builds the peer, module and test-only acceptance targets. It inspects their
revision labels, IDs, digests and platform, then starts containers by
immutable ID with pulling disabled. The relay lives in the acceptance
target only. Rebuilding can change digests when Ubuntu packages change.
Record the SHA, runtime and candidate digests for each pass.

## Read the evidence

Expect `status` to be `passed`, both runtime versions and build commits,
Agent plan status 200 and the following two completed rounds.
The Hub container ID stays the same. Its process start time must change
for `hub_process_restarted` to be true.

| Observation | Initial | After restarting the same Hub |
| --- | --- | --- |
| Relay MQTT sessions | At least one | Higher than the first round |
| Desired value read by Blood and independently read back upstream | 42 | 43 |
| Probe ready and relay to module ping | true and 200 | true and 200 |
| Unknown method on a connected module | Application 404 | Application 404 |
| Missing module | Gateway 404 | Gateway 404 |
| Relay to device, withheld reply, subsequent call | 207, local deadline, 207 | 207, local deadline, 207 |

The [caller and leaf](../tools/acceptance_probe.py) use distinct identities.
The caller waits for a successful probe ping and for the
[Blood relay](../tests/module/acceptance.blood) to confirm its reported
patch. An independent reader checks the patch received by the upstream
fixture through Edge Hub. The leaf subscribes at QoS 1 and observes all
three requests, deliberately withholding the middle response. The relay
matches the operation ID before answering the original request. Only
readiness probes retry. A timeout leaves remote execution uncertain.

[The fixture](../tools/acceptance_fixture.py) supplies synthetic trust,
workload signing, device scope, upstream MQTT twins and the local management
API. The Agent plans a one-Hub deployment against this API. Only the expected
Hub prepare, create and start requests can trigger the runner. It launches
its own pinned image with fixed settings and ignores submitted container
options. Each module gets a separate workload socket. The Agent's backup
encryption endpoint returns a disposable placeholder. There is no backup
restore test. The host Edge daemon, provisioning and cloud ingestion stay
listed as skipped. The check demonstrates gateway traffic and Agent planning
under these conditions only.

## Stop and recover

The lab starts empty and has no input for editing an existing deployment
or importing routes. Only containers and the network bearing this run's
random ownership label are removed. The runner checks that both sets are
empty. Expect `restored_empty_lab` to be true on both runs. The second
command sends a real SIGTERM after the Agent plan and must report
`interrupted` with no traffic rounds. SIGINT and SIGTERM during a lab run
stop and reap a running image builder. During deployment they take
effect after the current bounded engine command returns. Local image
layers can stay cached.

Treat any other exit or missing evidence as a failed run. Check the stage,
local image pins, rootless networking and subnet availability. After a
power loss or forced kill inspect resources labeled
`org.azure-iot-sdk-blood.acceptance` in the disposable engine. Remove only
confirmed lab resources or discard that environment. Never prune a shared
engine. Keep only the reviewed JSON. Engine inspection, temporary files
and raw logs can contain synthetic credentials or private host details.
