"""Check an authenticated azure_iot source set without Git or a producer checkout."""

import argparse
import hashlib
import io
import json
import re
import sys
import tarfile
import tempfile
import zlib
from pathlib import Path

REPOSITORY = "https://github.com/ryanceicher/azure-iot-sdk-blood"
LIMIT = 16 * 1024 * 1024
# The verifier itself is covered by the authenticated SHA256SUMS. No archive,
# checkout or manifest can add to this list at verification time.
PROJECT = frozenset(
    """
.agents/skills/verify-azure-iot-sdk-blood/SKILL.md
.dockerignore
.editorconfig
.gitattributes
.github/ISSUE_TEMPLATE/bug.yml
.github/ISSUE_TEMPLATE/config.yml
.github/ISSUE_TEMPLATE/feature.yml
.github/ISSUE_TEMPLATE/question.yml
.github/ISSUE_TEMPLATE/work-item.yml
.github/pull_request_template.md
.github/workflows/ci.yml
.github/workflows/pr-evidence.yml
.gitignore
AGENTS.md
CHANGELOG.md
CODE_OF_CONDUCT.md
CONTRIBUTING.md
Containerfile
LICENSE
MAINTAINERS.md
Makefile
README.md
SECURITY.md
docs/README.md
docs/acceptance.md
docs/architecture.md
docs/bundle.md
docs/client.md
docs/compatibility.md
docs/container.md
docs/dependencies.md
docs/install.md
docs/lifetime.md
docs/quickstart.md
docs/release.md
docs/routing.md
docs/toolchain.md
docs/trust.md
docs/windows.md
examples/filter/main.blood
examples/filter/package.blood
examples/invoke/main.blood
examples/invoke/package.blood
examples/methods/main.blood
examples/methods/package.blood
examples/worker/README.md
examples/worker/main.blood
examples/worker/package.blood
lib/client.blood
lib/client_tests.blood
lib/events.blood
lib/invoke.blood
lib/invoke_tests.blood
lib/message.blood
lib/message_tests.blood
lib/method.blood
lib/method_tests.blood
lib/native.blood
lib/native/clock.h
lib/native/edge.c
lib/native/invoke.c
lib/native/invoke.h
lib/options.blood
lib/package.blood
lib/twin.blood
lib/twin_tests.blood
package.lock
ruff.toml
t3.json
tests/git_fixture.py
tests/lifetime.c
tests/module/acceptance.blood
tests/module/boundaries.blood
tests/module/invoke.blood
tests/module/lifetime.blood
tests/module/main.blood
tests/module/methods.blood
tests/module/package.blood
tests/module/recovery.blood
tests/module/rotation.blood
tests/module/routing.blood
tests/module/twin_recovery.blood
tests/module/workload.blood
tests/native_queue.c
tests/test_acceptance.py
tests/test_adapter_install.py
tests/test_blood_toolchain.py
tests/test_bundle.py
tests/test_candidate.py
tests/test_compatibility.py
tests/test_docs.py
tests/test_hooks.py
tests/test_inventory.py
tests/test_lifetime.py
tests/test_pr_gate.py
tests/test_pr_workflow.py
tests/test_publication.py
tests/test_release.py
tests/test_repo.py
tests/test_routing.py
tests/test_source_identity.py
tests/test_tls_rejection.py
tests/test_worktrees.py
tools/acceptance_fixture.py
tools/acceptance_probe.py
tools/blood_toolchain.py
tools/candidate_offline.py
tools/check_acceptance.py
tools/check_adapter.py
tools/check_candidate.py
tools/check_diagnostics.py
tools/check_image.py
tools/check_lifetime.py
tools/check_rotation.py
tools/check_routing.py
tools/check_sdk.py
tools/check_stalls.py
tools/compatibility.py
tools/docs.py
tools/edge_peer.py
tools/gitleaks.toml
tools/hooks.py
tools/image_peer.py
tools/install_adapter.py
tools/inventory.py
tools/method_peer.py
tools/native-pins.json
tools/native.py
tools/pr_gate.py
tools/publication.py
tools/rehearse_release.py
tools/repo.py
tools/requirements-lint.txt
tools/requirements-markdown.txt
tools/restore-topics.patch
tools/routing_probe.py
tools/stage_bundle.py
tools/verify_bundle.py
tools/verify_edge.py
tools/windows.ps1
tools/windows/azure-sdk.patch
tools/windows/c-utility.patch
tools/windows/vcpkg.json
tools/worktree_setup.py
workspace.blood
""".split()
)
NOTICES = frozenset(
    """
LICENSE
THIRD-PARTY-NOTICES/blood/LICENSE
THIRD-PARTY-NOTICES/blood/THIRD-PARTY-NOTICES.md
THIRD-PARTY-NOTICES/blood/UNICODE-LICENSE.txt
THIRD-PARTY-NOTICES/native/LICENSE
THIRD-PARTY-NOTICES/native/c-utility/LICENSE
THIRD-PARTY-NOTICES/native/deps/azure-macro-utils-c/LICENSE
THIRD-PARTY-NOTICES/native/deps/c-build-tools/LICENSE
THIRD-PARTY-NOTICES/native/deps/c-logging/LICENSE
THIRD-PARTY-NOTICES/native/deps/ctest/LICENSE
THIRD-PARTY-NOTICES/native/deps/parson/LICENSE
THIRD-PARTY-NOTICES/native/deps/uhttp/LICENSE
THIRD-PARTY-NOTICES/native/deps/umock-c/LICENSE
THIRD-PARTY-NOTICES/native/provisioning_client/deps/RIoT/LICENSE
THIRD-PARTY-NOTICES/native/provisioning_client/deps/utpm/LICENSE
THIRD-PARTY-NOTICES/native/thirdpartynotice.txt
THIRD-PARTY-NOTICES/native/uamqp/LICENSE
THIRD-PARTY-NOTICES/native/umqtt/LICENSE
""".split()
)
FILES = PROJECT | NOTICES | {"DEPENDENCIES.json"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def identity(tag, revision):
    require(re.fullmatch(r"v(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", tag), "invalid release tag")
    require(re.fullmatch("[0-9a-f]{40}", revision), "expected full lowercase Git revision")
    return "azure_iot-" + tag[1:]


def metadata(files, tag, revision):
    require(files.keys() == FILES, "unexpected source file set")
    version = tag[1:]
    package = files["lib/package.blood"].decode()
    workspace = files["workspace.blood"].decode()
    notes = files["CHANGELOG.md"].decode()
    deps = json.loads(files["DEPENDENCIES.json"])
    native, blood = deps["native"], deps["blood"]
    require(
        deps["format"] == 1
        and deps["project"] == "azure_iot"
        and deps["revision"] == revision
        and deps["version"] == version
        and re.findall(r'^\s*version:\s*"([^"]+)"\s*$', package, re.M) == [version]
        and re.findall(r'^\s*name:\s*"([^"]+)"\s*$', package, re.M) == ["azure_iot"]
        and re.findall(r"^## (v\S+)", notes, re.M)[:1] == [tag],
        "release notes, package, tag or inventory revision mismatch",
    )
    require(
        re.findall(r'^\s*toolchain:\s*"([^"]+)"\s*$', workspace, re.M) == [blood["version"]]
        and native["archive"] == f"libazure_iot_edge_v{native['abi']}.a"
        and f'"{native["archive"][3:-2]}"' in package,
        "Blood pin or native ABI mismatch",
    )
    pins = json.loads(files["tools/native-pins.json"])
    catalog = pins["sources"]
    sources = native["sources"]
    require(sources.keys() == catalog.keys() and "." in sources, "missing native source")
    for path, expected in catalog.items():
        require(
            all(sources[path][key] == value for key, value in expected.items())
            and re.fullmatch("[0-9a-f]{40}", expected["revision"]),
            "native dependency mismatch",
        )
    require(deps["notices"] == {p: digest(files[p]) for p in NOTICES}, "notice mismatch")
    return dict(
        format=1,
        repository=REPOSITORY,
        project="azure_iot",
        revision=revision,
        version=version,
        tag=tag,
        blood=blood,
        native=dict(
            abi=native["abi"],
            stamp=native["stamp"],
            inputs_sha256=native["inputs_sha256"],
            revisions={path: item["revision"] for path, item in catalog.items()},
        ),
        files={p: digest(data) for p, data in files.items()},
    )


def tar_bytes(prefix, files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in sorted(files.items()):
            # TarInfo defaults to uid/gid/mtime zero, empty owner names and 0644.
            info = tarfile.TarInfo(prefix + "/" + name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def unpack(prefix, compressed):
    # Deflate, no optional fields (including filename), zero timestamp.
    require(compressed[:8] == b"\x1f\x8b\x08\x00\x00\x00\x00\x00", "unexpected gzip header")
    stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
    raw = stream.decompress(compressed, LIMIT + 1)
    require(len(raw) <= LIMIT and stream.eof and not stream.unused_data, "invalid gzip stream")
    files = {}
    # Read just the expected regular USTAR headers. No extraction, link
    # resolution, sparse expansion or interpretation of extended headers.
    cursor = 0
    for name in sorted(FILES):
        header = raw[cursor : cursor + tarfile.BLOCKSIZE]
        info = tarfile.TarInfo.frombuf(header, "utf-8", "strict")
        require(
            info.name == prefix + "/" + name
            and info.type == tarfile.REGTYPE
            and 0 <= info.size <= LIMIT,
            "unexpected archive member or type",
        )
        start = cursor + tarfile.BLOCKSIZE
        files[name] = raw[start : start + info.size]
        blocks = (info.size + tarfile.BLOCKSIZE - 1) // tarfile.BLOCKSIZE
        cursor = start + blocks * tarfile.BLOCKSIZE
    require(tar_bytes(prefix, files) == raw, "noncanonical archive or extra entries")
    return files


def downloads(files, tag, revision, compressed):
    name = identity(tag, revision) + "-source.tar.gz"
    manifest = metadata(files, tag, revision)
    manifest["archive"] = {"name": name, "sha256": digest(compressed)}
    assets = {
        name: compressed,
        "manifest.json": encode(manifest),
        "verify_bundle.py": files["tools/verify_bundle.py"],
    }
    assets["SHA256SUMS"] = "".join(f"{digest(data)}  {p}\n" for p, data in assets.items()).encode()
    return assets


def read_asset(path):
    require(not path.is_symlink() and path.is_file(), "missing or nonregular asset")
    with path.open("rb") as source:
        data = source.read(LIMIT + 1)
    require(0 < len(data) <= LIMIT, "empty or oversized asset")
    return data


def verify(folder, tag, revision):
    prefix = identity(tag, revision)
    compressed = read_asset(folder / (prefix + "-source.tar.gz"))
    files = unpack(prefix, compressed)
    expected = downloads(files, tag, revision, compressed)
    names = {p.name for p in folder.iterdir()}
    require(names in (set(expected), {*expected, "SHA256SUMS.sig"}), "unexpected download set")
    if "SHA256SUMS.sig" in names:
        read_asset(
            folder / "SHA256SUMS.sig"
        )  # Signature authentication is a separate prerequisite.
    for name, data in expected.items():
        require(read_asset(folder / name) == data, f"changed asset {name}")
    return files


def extract(folder, files):
    require(files.keys() == FILES, "invalid extraction list")
    require(not folder.exists() and not folder.is_symlink(), "choose an unused extraction path")
    with tempfile.TemporaryDirectory(dir=folder.parent) as work:
        root = Path(work) / "source"
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        root.rename(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--directory", type=Path, default=Path.cwd())
    parser.add_argument("--extract", type=Path, help="write verified source into a new directory")
    args = parser.parse_args()
    files = verify(args.directory, args.tag, args.revision)
    if args.extract:
        extract(args.extract, files)
    print(
        f"Verified {len(files)} files for {args.tag} at {args.revision}. Check signatures separately."
    )


ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, tarfile.TarError, zlib.error)
if __name__ == "__main__":
    try:
        main()
    except ERRORS as exc:
        sys.exit(f"Bundle check failed — {exc}")
