# Security policy

## Get help

- For a usage question, check the [client guide](docs/client.md) and
  [supported behavior](docs/compatibility.md#v010-support-contract).
  Choose [Usage question](https://github.com/ryanceicher/azure-iot-sdk-blood/issues/new?template=question.yml)
  for help with a public, synthetic example.
- For an ordinary defect, file a [Bug report](https://github.com/ryanceicher/azure-iot-sdk-blood/issues/new?template=bug.yml)
  with the revision and a minimal, repeatable failure.
- For a suspected vulnerability, exposed secret or potentially sensitive
  reproducer, [report privately](#report-privately). If unsure, start there.
  Public forms and PRs are visible to everyone.

## Supported versions

Check [Releases](https://github.com/ryanceicher/azure-iot-sdk-blood/releases)
for the current version and dated support notices. Until the first stable
release entry appears there, the [maintainer](MAINTAINERS.md) triages
reports against the development branch `main`. A package version in a
checkout, a draft or a prerelease does not start a support period.

Starting with the first published non-prerelease (planned v0.1.0), this
single-maintainer project supports the newest patch of the latest released
0.x minor line. A new patch replaces the preceding patch. A new minor ends
support for the previous line on publication. For example, 0.1.1 would
replace 0.1.0 and 0.2.0 would retire all of 0.1.x. The maintainer can also
retire a line on a date announced in the release notes and this policy.
Check both before deployment. Review the policy again before 1.0.

Confirmed defects and security fixes are prioritized by impact and available
maintainer time. Expect a new patch for a compatible fix or a migration
notice if a new minor is required. There are no routine backports to older
lines or promises of a fix by a particular date. For an unsupported version,
upgrade and reproduce ordinary defects on the current release. Report
potential security issues privately even if the installed version is old.

Follow the [upgrade policy](docs/compatibility.md#upgrade-policy). Review
release notes and [security advisories](https://github.com/ryanceicher/azure-iot-sdk-blood/security/advisories),
pin the new full revision, update the lockfile, rebuild the matching native
adapter and relink the application. Retest on a disposable deployment before
rolling out the new module image.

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

## What happens next

The maintainer aims to acknowledge private reports within seven calendar
days and send an initial assessment or progress update within 21 days of
receipt. While investigating, the aim is an update every 30 days or on a
material change. These are best-effort targets. If a reply is overdue,
follow up in the same private conversation.

The maintainer confirms affected versions and impact, works on a fix or
mitigation privately and agrees on disclosure timing with the reporter
where possible. For dependency defects, coordinate through the upstream
project's private security channel, sharing only the necessary details.
Track the upstream fix, update the pin and retest affected builds. The
maintainer publishes a GitHub advisory with affected versions, impact,
mitigations and upgrade steps when a fix is available or earlier if users
need to act. Credit the reporter with consent. Keep identities, private
reports and sensitive reproductions out of the public notice.

## If a credential was exposed

Stop sharing the material and revoke or rotate the affected credential through
its issuer. Contact the maintainer privately about cleanup. Deleting the latest
copy can leave earlier commits, forks and logs exposed.

Local scanning, CI and GitHub push protection are complementary checks. They can
miss sensitive data. Review the staged diff and every outgoing commit yourself.
Use disposable local infrastructure for ordinary tests. Live Azure operations
require explicit approval.
