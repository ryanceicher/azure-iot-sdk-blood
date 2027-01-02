# Reviewing trust boundaries and diagnostics

Review a **specific full commit** and its dependencies before making a
release decision. The [OpenSSF baseline](https://baseline.openssf.org/versions/2026-08-28.html)
informs this process, especially OSPS-SA-03.01 and OSPS-SA-03.02. This
review makes no certification claim.

## Which component can see which data

The deployment flows below use Linux. In [Windows development](windows.md),
plain HTTP on IPv4 loopback replaces the Unix workload socket. Other local
processes may reach that peer. Use only synthetic identities, trust material
and signing responses on a trusted machine. Gateway TLS remains enabled.

| Flow | SDK behavior | Operator or application responsibility |
| --- | --- | --- |
| Source and native code to module process | Blood checks dependency grants. The adapter checks ABI and C SDK version. The private archive executes inside the process. | Verify source, toolchain, patches and linker inputs. Restrict writes to the prefix. A matching ABI alone cannot establish provenance. A native library can read process memory. |
| Edge environment to Blood and C | Opening validates names, IDs, socket form and SAS mode, rejects ambiguous connection strings and compares the environment with libc. Configuration errors carry fixed variable names or categories. | Trust the host, deployment and process environment. Keep them stable. An allowed hostname or socket path can still refer to the wrong endpoint. |
| Module to workload service | The Unix socket supplies trust material and signing results. The SDK uses a signature without requesting a private signing key. | Edge owns provisioning, key protection and access control. Mount only the intended workload endpoint, restrict local access and keep a reliable clock. Treat access to signing and returned credentials as sensitive. |
| Module to MQTT and HTTPS | TLS authenticates the gateway against supplied trust and hostname. HTTPS fetches trust per call, avoids proxies and redirects and separates gateway status from target status. MQTT uses trust from open. | Trust the issuer and intended gateway. Reopen after an MQTT trust change. The runtime owns authorization and routing. Authentication alone does not validate application inputs or downstream delivery. |
| Peer to native callback to Blood | Owned events carry messages, method data and twins. The [native adapter](architecture.md#native-boundary) bounds queueing and defers method replies. Local API errors distinguish invalid data, capacity and transport failures. | Treat every payload, property, method and status as untrusted. Check authorization, schema and bounds before applying changes. Use one owner, reconcile uncertain operations and isolate a blocked process. |
| Application to logs or storage | The SDK returns method payloads even for application errors, original twin text and copied inputs to the application. Unread events can also appear at close. | Avoid dumping events, close reports, command lines or environment variables. Enforce log access, retention, crash dump and tracing policies outside the SDK. |

## What examples and test tools expose

The [filter](../examples/filter/main.blood) prints an error category or a
delivery summary. The [method server](../examples/methods/main.blood)
can intentionally echo a value **to its caller**. Use synthetic data.
The [caller](../examples/invoke/main.blood) prints the returned application
status and either literal `null` or `[payload omitted]`. Its JSON arguments
can be visible to the shell and process inspector. Do not pass private
data there. Applications using the API receive the entire result.

The optional [worker example](../examples/worker/README.md)
writes the validated numeric threshold to standard error when it applies
a setting. It also logs operation IDs, outcomes, status codes and counts.
Use synthetic settings for the example. If a threshold is sensitive,
omit the value before deploying or sharing logs.

For a public report include a reviewed revision, platform, tool versions,
a synthetic case name, observed category, expected outcome and counts.
Review each field. Remove device, module and host names, endpoints,
tokens, signing inputs, workload responses, key material, private paths
and payloads. Use the [private reporting channel](../SECURITY.md#report-privately)
for confidential material. Stop sharing a suspect artifact and follow
the [exposure procedure](../SECURITY.md#if-a-credential-was-exposed).

## Repeatable release review

1. In a trusted, clean checkout, run `git rev-parse HEAD` and `make check`.
   To repeat the focused check after `make sdk-build`, use
   `python3 -E -s -B -W error tools/check_diagnostics.py` with port 8883
   free. No deployment credentials are needed.
2. The [driver](../tools/check_diagnostics.py) supplies distinctive
   synthetic values for invalid settings, a refused signed MQTT session,
   workload trust and signing errors, invalid invocation arguments and
   HTTP errors. It checks process output, a successful forwarding recovery,
   captured verifier stdout and stderr and temporary JSON records for
   both success and deliberate failure. The failed record must stay failed.
   The Blood release test also checks both success and error output from
   the example's result formatter. The raw captures are discarded.
3. Inspect the candidate's CI logs and any **additional** reports, bundles
   and example output before sharing. Marker checks cover selected values
   and encodings. They cannot detect every secret, encoding or future log.
   Recheck verbose dependencies and failure paths when pins change.
4. A reviewer independent of the author records the full SHA, flows
   examined, checks run, disposition and outstanding follow-up in the
   PR or restricted release record. Resolve blockers privately, then
   repeat the affected checks and review on the changed candidate.
