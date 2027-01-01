# Dependency inventory and notices

The proposed download contains project source, its Apache-2.0
[license](../LICENSE), a machine-readable inventory and notices. The
compiler, fetched C repositories, native archive, executables and images
are separate build inputs or local products. Keep generated assets under
`dist/` or in an empty external directory.

## Stage the source notices

Use a clean reviewed Git checkout on Linux AMD64 after
[trusted setup](../CONTRIBUTING.md#trusted-setup). Setup records the SHA-256
of the native source catalog, build options, archive order and build stamp
in the private prefix. For a missing or changed digest, move that old local
`dist/native/sdk` aside, run `make setup-native` and check the new prefix.
Do not edit its stamp.

```sh
set -eu
python3 -E -s -B tools/inventory.py stage dist/source-notices
python3 -E -s -B tools/inventory.py verify dist/source-notices
```

[The inventory](../tools/inventory.py) binds `DEPENDENCIES.json` to the
full commit, package, ABI, compiler archive and installed tree, native
build stamp, CMake options, library order and base image. Each notice is
listed by relative name and SHA-256. Verification reconstructs the set
and compares bytes. A missing notice, an extra file or a changed inventory
fails. Staging requires a new directory.

| Material | Where it is used | Notice or source of terms |
| --- | --- | --- |
| Project | Source, two adapter objects and examples | Top-level `LICENSE` |
| Blood | Build tool and standard library | `THIRD-PARTY-NOTICES/blood` includes Blood, Unicode and third-party notices |
| Azure C SDK and selected submodules | Eleven archives combined with the two adapter objects | `THIRD-PARTY-NOTICES/native` preserves upstream licenses and `thirdpartynotice.txt` |
| Other top-level gitlinks | Fetched for the pinned build, no library selected for the combined archive | Existing license files are retained for reference. The test runner switcher has no top-level license at this pin and is marked `NOASSERTION` |
| Host libraries | Dynamic dependencies resolved by the loader | The operating system supplies these under its package terms |
| Optional Ubuntu module | Installed packages, selected executables and their notices | Check package copyright files under `/usr/share/doc` and project notices under `/usr/share/doc/azure_iot` |

[The catalog](../tools/native-pins.json) identifies all 13 top-level
gitlinks. [Setup](../tools/native.py) checks their origins, pinned commits,
checked-out revisions and notice digests. It does not fetch nested test
repositories. Selection describes archive inputs. Linkers may extract
only some objects and headers can contribute code independently.

## Inspect compiled assets

Run only in a trusted build environment. Compiled staging rebuilds the
local examples. Verification inspects the existing executables. Both use
GNU ar, readelf and **ldd before comparing evidence**, so use only trusted
locally built binaries and images. Never inspect untrusted downloads this
way. To include the optional [module](container.md), build
the clean commit with its revision label and inspect the immutable image ID.

```sh
set -eu
head=$(git rev-parse HEAD)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/src"
git archive -o "$work/source.tar" "$head"
tar -xf "$work/source.tar" -C "$work/src"
podman build --layers --target module --iidfile "$work/image" \
  --label "org.opencontainers.image.revision=$head" "$work/src"
image=$(cat "$work/image")
python3 -E -s -B tools/inventory.py stage dist/compiled-notices --image "$image"
python3 -E -s -B tools/inventory.py verify dist/compiled-notices --image "$image"
```

Use `--compiled` instead of `--image "$image"` in both commands for a
host-only check. The output adds two evidence files.

- `BUILD.json` records the archive and member hashes, including duplicate
  names, all 11 input archives, host ELF dependencies and resolved file
  digests. With an image it also records the digest, installed Ubuntu
  packages and versions, executable hashes and library-to-package mappings.
  Image inspection checks package presence, revision, platform, runtime
  user and the installed project and third-party notices.
- `SBOM.cdx.json` uses [CycloneDX 1.6 JSON](https://cyclonedx.org/docs/1.6/json/).
  Validate with its [JSON schema](https://cyclonedx.org/schema/bom-1.6.schema.json).
  Host executables link to their interpreter, direct and transitive shared
  libraries, compiler and local adapter inputs. Image executables link to
  the selected sources, compiler and Ubuntu packages owning their runtime
  libraries. Local archive hashes describe only the host build.
  Preserve both evidence files with the exact asset they describe.
  Local compiler and operating-system updates can change these results.

Do not infer identical builds from a revision label. A maintainer must
verify the reviewed source and build procedure, retain the output digest
and review the terms for any proposed binary or image distribution.
The source bundle does not ship either compiled evidence file.

## Reassess a pin

Before each candidate, review the [Azure SDK support policy](https://github.com/Azure/azure-iot-sdk-c/blob/main/README.md),
[upstream advisories](https://github.com/Azure/azure-iot-sdk-c/security),
[Blood releases](https://github.com/anomalyco/blood/releases),
[Ubuntu security notices](https://ubuntu.com/security/notices) and the
upstream projects in the catalog. Check affected ranges against each
commit, distro revision and actual build configuration. Record exposure,
impact, fix availability, owner and next check. Block a release with an
unresolved material exposure. Use [private reporting](../SECURITY.md#report-privately)
for confidential details.

Update one pin and its dependent catalog entries together. Inspect
upstream diffs, licenses, build switches and local patches. Confirm the
[extended method callback and ownership rules](architecture.md) in the
new constructor, MQTT callback and response paths. Verify exactly one
consumption of each retained handle on reply, expiry, rejection, disconnect
and close. Exercise opt-out, stale requests, saturation and reconnects.
Rebuild cleanly, run `make check`, rerun the lifetime and gateway exercises
used for the candidate, regenerate both inventories and review the diff.
Never reuse prior sign-off for changed bytes.
