# Rehearse and authorize a release

Status is **unreleased**. Publication requires a separate decision by
[the maintainer](../MAINTAINERS.md). The rehearsal has no publisher,
network client, GitHub credentials or production signing key. Never
treat a successful exercise as authorization.

## Rehearse offline

Start with the complete candidate after [staging twice](bundle.md).
Keep the two copies and review their digests. Install OpenSSH with
[`ssh-keygen -Y` support](https://man.openbsd.org/ssh-keygen.1).
Use a trusted Linux AMD64 checkout and run from its root. Continue with
`rev` and `work` set as in the staging guide.

```sh
set -eu
python3 -E -s -B tools/rehearse_release.py "$work/first" \
  --tag v0.1.0 --revision "$rev" >"$work/rehearsal.json"
cat "$work/rehearsal.json"
```

[The rehearsal](../tools/rehearse_release.py) rebuilds the unsigned files
and compares every byte to the reviewed set. It models approval, current
main, checks and an unused tag with **synthetic** records. It signs a
copy with a temporary Ed25519 key, interrupts a local draft after two
files, detects a conflicting partial upload and resumes the unchanged
draft to five files. A second retry must leave every byte unchanged.
A separate download directory verifies the signature, checksums,
repository, tag, commit and shipped verifier in an isolated process.
The key, test signature and simulated draft are discarded.

Record the receipt including the revision, reviewed checksum digest,
blocked cases, retry counts and `published: false`. Keep it with the
independent review, build and extraction evidence. The exercise checks
the response to a reserved tag after a simulated defect. Notifications,
platform access controls and GitHub availability require human review.

## Select and approve one commit

1. Confirm the canonical [repository](https://github.com/ryanceicher/azure-iot-sdk-blood)
   and the maintainer's authority. Require an explicit go decision on
   the [readiness issue](https://github.com/ryanceicher/azure-iot-sdk-blood/issues/45).
   Resolve outstanding risks or record an approved scope change. Review
   support wording, private reporting, notices and release notes. Update
   development-only wording through a reviewed PR before selecting a
   release commit. Never edit staged files to turn a draft into a release.
2. Fetch the canonical `main`. Record and compare the remote tip, checkout
   SHA and approved SHA. Each must be identical. In GitHub inspect the
   latest **push** checks for that exact commit from GitHub Actions.
   Require successful Repository and Blood Linux AMD64 jobs and every
   additional applicable required check. Separately confirm PR evidence
   and independent review of the final merged changes. PR evidence runs
   on PR events. A missing, stale, skipped, failed or pending result
   stops the release. Recheck current rules, reviewed inputs and remote
   state immediately before signing and again before publication.
3. Require an unused version and tag. Inspect remote tags and all
   releases, including private drafts visible to the publisher. A lookup
   error, existing tag or conflicting draft is a stop. To resume the one
   recorded unpublished draft, use the recovery procedure below.
4. Run `make check` and the documented candidate and outside-consumer
   tests at that commit. Reproduce the [source set](bundle.md), verify a
   clean extraction and rehearse. Record the exact SHA, version, tag,
   release notes from that commit, SHA-256 of `SHA256SUMS`, reviewed
   asset hashes and check URLs. Have an independent reader verify the
   downloads. The maintainer must approve this exact record before any
   production signature, tag or publication. A change restarts review.

The existing [CI](../.github/workflows/ci.yml) and [evidence workflow](../.github/workflows/pr-evidence.yml)
use read-only permissions and commit-pinned actions. They receive no
release key or publishing credential. Keep the signing key offline and
separate from CI. Use the maintainer's GitHub access only for the
[manual release](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository).
No job needs release write access or an OIDC token for this procedure.

## Authenticate the approved files

This project uses a maintainer signature over `SHA256SUMS`. That file
covers the archive, verifier and manifest. The manifest identifies the
project, tag, full commit, notes and file digests. A signature binds the
approved bytes to a key. It cannot establish the quality of the build
or the outcome of CI.

Before signing, establish a dedicated release key. Distribute its public
fingerprint and allowed-signers file through an independently authenticated
maintainer channel. Confirm the fingerprint out of band and check current
revocation and rotation information. Use the exact principal
`ryanceicher/azure-iot-sdk-blood` and restrict the allowed key to the
`azure-iot-sdk-blood-release` namespace. Never trust an identity only
because it accompanied a download. Stop if the key cannot be established.

Only after approval, the maintainer signs an unchanged copy of the four
files in a separate directory. Confirm its independently approved
`SHA256SUMS` digest and absence of an old signature first. Set
`expected_sums` to that approved lowercase digest and `release_key` to
the protected signing identity outside the checkout.

```sh
set -eu
test ! -e SHA256SUMS.sig
test ! -L SHA256SUMS.sig
test "$(sha256sum SHA256SUMS)" = "$expected_sums  SHA256SUMS"
(
  list=$(mktemp)
  trap 'rm -f -- "$list"' EXIT
  sha256sum azure_iot-0.1.0-source.tar.gz manifest.json verify_bundle.py >"$list"
  cmp "$list" SHA256SUMS
)
sha256sum --strict --check SHA256SUMS
ssh-keygen -Y sign -f "$release_key" -n azure-iot-sdk-blood-release SHA256SUMS
sha256sum SHA256SUMS.sig
```

Record the signature file digest with the other approved hashes. Share
this final record through an authenticated channel independent of the
downloads. A valid signature authenticates the checksum text. Comparing
the signature file's own hash also checks its exact bytes.

## Verify independently

A second verifier on another trusted host needs the expected full
`rev` and a trusted allowed-signers file `allowed` outside the empty
download directory. Check the canonical repository and tag target
against the approved record. From that independent record set
`expected_sums` and `expected_sig` to the lowercase SHA-256 digests of
`SHA256SUMS` and `SHA256SUMS.sig`. Stop if any value is missing.
Download only the five project files. Use GNU coreutils and `cmp` to
require exactly the three approved names and hashes before running Python.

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

Require signature success, exactly the three expected checksum successes
and a successful policy check. Stop on a wrong publisher, source or
asset. Follow [the extraction and smoke procedure](bundle.md#check-the-downloads-separately).
GitHub's [automatic source archives](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives)
are separate snapshots. The project signature does not cover them.
They lack staged dependency notices and cannot substitute for the bundle.

## Publish once and recover safely

- In the canonical repository prepare a new GitHub draft for the unused
  tag targeting the exact approved commit. If the interface cannot select
  that commit, stop. Keep the release notes tied to the reviewed changelog.
  Include the full SHA, verification steps, independent key lookup
  instructions, supported scope and known limits. Record the draft ID,
  tag, target, notes and five file hashes. Attach the four reviewed files
  and signature unchanged. Download them again from the draft, compare
  every digest and repeat independent verification before publishing.
- If interrupted, stop and inspect the recorded draft by ID. Confirm
  ownership, unpublished state, unchanged approval, tip, checks, tag,
  target and notes. Compare the complete remote file list, sizes and
  hashes to the reviewed set. Resume only an exact subset by uploading
  missing files. Retry with nothing missing is a verification pass.
  A [failed upload](https://docs.github.com/en/rest/releases/assets)
  can leave an empty placeholder. Stop on it or any differing bytes.
  Investigate privately and require a new authorized draft decision.
  Never use an overwrite option or reuse an existing tag.
- After rechecking every gate, only the maintainer may publish the
  approved draft. Verify the public tag resolves to the approved commit,
  download the five files into an empty directory, verify again and
  record the public URL, asset IDs, hashes and time. If publication
  status is uncertain, inspect that same release before taking any action.
- Prefer [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)
  when separately authorized. They protect published assets and the
  associated tag and generate release attestations. Notes can still
  change. Check the setting and verify available attestations separately.
  This rehearsal changes no settings and creates no GitHub
  [build attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations).
- If a defect appears after publication, stop promotion. Preserve the
  original tag, assets and evidence. Warn users in the release notes and
  the project's support channel with affected versions, safe mitigation
  and rollback advice. For a suspected security issue use
  [private reporting](../SECURITY.md#report-privately), coordinate disclosure
  and publish an advisory when appropriate. Revoke a compromised key and
  distribute its replacement independently. Prepare a corrected version
  through a new PR, retest and repeat the complete approval process with
  a new tag. Link the correction from the affected release.
