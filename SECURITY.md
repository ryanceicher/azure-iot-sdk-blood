# Security policy

This independent project is in setup. The [maintainer](MAINTAINERS.md) handles
reports against `main`. There are no released SDK versions or backport commitments.

## Report privately

Use [Report a vulnerability](https://github.com/ryanceicher/azure-iot-sdk-blood/security/advisories/new).
Keep vulnerability details out of public issues, reviews and logs. If you cannot
use the form, ask the maintainer for a private channel without describing the
vulnerability in public.

Provide the affected revision, environment, impact, expected behavior and a
minimal reproduction using disposable identities. Remove connection strings,
SAS tokens, signing inputs, certificates, private keys, real hostnames and IDs,
message bodies, twin documents and deployment settings. Never attach a live
environment dump.

## If a credential was exposed

Stop sharing the material and revoke or rotate the affected credential through
its issuer. Contact the maintainer privately about cleanup. Deleting the latest
copy can leave earlier commits, forks and logs exposed.

Local scanning, CI and GitHub push protection are complementary checks. They can
miss sensitive data. Review the staged diff and every outgoing commit yourself.
Use disposable local infrastructure for ordinary tests. Live Azure operations
require explicit approval.
