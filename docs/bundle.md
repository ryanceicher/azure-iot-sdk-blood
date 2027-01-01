# Stage and verify a source candidate

The proposed v0.1.0 download is source for Linux AMD64. It includes
the versioned notes, public examples, build and test inputs, project
license, [dependency catalog and notices](dependencies.md). Executables,
native archives, compiler installations and container images are local
build products. This procedure creates no tag, signature or release.

## Prepare the candidate

Use one complete reviewed commit with the fixes, tests, installation
tools and first-run guide for the [milestone](https://github.com/ryanceicher/azure-iot-sdk-blood/milestone/1).
A topic checkout missing even one required input, such as the changelog,
must fail staging. Follow [trusted setup](../CONTRIBUTING.md#trusted-setup)
on that revision and run `make check`. Compare the revision to the approved
40-character SHA independently. Set `rev` to that SHA and keep the two
new output paths outside the checkout.

```sh
set -eu
test "$(git rev-parse HEAD)" = "$rev"
work=$(mktemp -d)
for copy in first second; do
  python3 -E -s -B tools/stage_bundle.py "$work/$copy" --tag v0.1.0 --revision "$rev"
done
diff -r "$work/first" "$work/second"
cat "$work/first/SHA256SUMS"
```

[Staging](../tools/stage_bundle.py) accepts only clean, regular source
files whose bytes match their Git blobs. The explicit `PROJECT` set in
[the verifier](../tools/verify_bundle.py) covers the full approved source
tree, including contributor configuration and the CI definitions referenced
by the documentation. `NOTICES` includes the project license and the
third-party texts. The one other generated source entry is
`DEPENDENCIES.json`. Review every addition or deletion in the policy with
the corresponding Git change. Ignored local products, credentials and
logs are never selected. The pinned Gitleaks scan covers unpacked content
as well as the manifest and checksums. Generated entries are checked for
checkout and home paths. Inspect Git sources manually for private data,
machine-specific paths, embedded deployment settings and licensing.

The four unsigned project assets are the following.

- `azure_iot-0.1.0-source.tar.gz` has a single `azure_iot-0.1.0/` prefix.
  Read `CHANGELOG.md` in this snapshot for the proposed notes.
- `manifest.json` binds the project, full revision, version and intended
  tag to each file hash, archive hash, compiler pin, native ABI, build
  inputs and all SDK and submodule revisions.
- `verify_bundle.py` is identical to the verifier inside the archive.
- `SHA256SUMS` covers the three other assets. Retain the digest of this
  file in the independent review record. The publisher must authenticate
  it before distribution.

Canonical USTAR entries are sorted regular files, mode 0644, timestamp
and owner IDs zero, with empty owner names. The gzip header omits the
filename and uses time zero. JSON keys are sorted. Neither build paths
nor timestamps enter the metadata. Use the same CPython and zlib versions
for byte reproduction. Different deflate implementations can change
compressed bytes. Stop on any difference and reconcile it before approval.
There is no binary reproducibility claim.

## Check the downloads separately

Copy just the four files into an empty directory in another environment.
For a local rehearsal use an independently recorded checksum for
`SHA256SUMS` before executing the verifier. For an actual download require
the authorized maintainer signature over `SHA256SUMS` first. An attacker
able to change all the files can generate consistent checksums.
GitHub's automatic tag archives have different contents and hashes.

From the download directory set `rev` to the independently reviewed SHA.
Set `expected_sums` to the independently approved lowercase SHA-256 of
`SHA256SUMS`. Use CPython 3.11–3.14, GNU coreutils and `cmp`.
The verifier needs neither Git
nor the producer checkout. A detached `SHA256SUMS.sig` can accompany
these downloads. Its authenticity must be checked separately.

```sh
set -eu
test "$(sha256sum SHA256SUMS)" = "$expected_sums  SHA256SUMS"
(
  list=$(mktemp)
  trap 'rm -f -- "$list"' EXIT
  sha256sum azure_iot-0.1.0-source.tar.gz manifest.json verify_bundle.py >"$list"
  cmp "$list" SHA256SUMS
)
sha256sum --strict --check SHA256SUMS
destination=$(mktemp -d)
python3 -I -B verify_bundle.py --tag v0.1.0 --revision "$rev" \
  --extract "$destination/source"
cd "$destination/source"
make setup-blood setup-native doctor
make sdk-build
python3 -E -s -B tools/verify_edge.py --case environment --case forward
```

The verifier rejects missing, altered and extra downloads, a mismatched
version or revision, unknown paths, links, noncanonical USTAR headers
and gzip filenames or timestamps before writing a new directory.
It does not invoke Git,
execute archived programs or follow archive links. The subsequent
[smoke test](../README.md#try-the-local-module) needs native build tools,
network access to fetch pinned dependencies and a free loopback port 8883.
Expect both cases to pass and the JSON record under `dist/verification`
to identify an export with null Git fields. Keep the manifest and the
record together to associate the exercised binaries with this candidate.

For a negative control, copy the four assets again, remove the manifest
or alter a byte of the copied archive and check
that verification fails. Restore the original reviewed files and repeat.
Never repair a download by rewriting the checksums.
