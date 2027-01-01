"""Stage source notices and optionally inventory the actual native and image assets."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import blood_toolchain as blood
import native
from edge_peer import require

ROOT = native.ROOT
BLOOD_NOTICES = ("LICENSE", "THIRD-PARTY-NOTICES.md", "UNICODE-LICENSE.txt")
ARCHIVE = "libazure_iot_edge_v3.a"
NOTICES = "THIRD-PARTY-NOTICES"
REVISION = "org.opencontainers.image.revision"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def output(*args, cwd=ROOT):
    return subprocess.check_output(
        args, cwd=cwd, timeout=90, text=True, env={**os.environ, "LC_ALL": "C"}
    ).strip()


def checkout():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args):
        return subprocess.check_output(
            ["git", "--git-dir=.git", "--work-tree=.", *args], cwd=ROOT, env=env, text=True
        ).strip()

    require(not git("status", "--porcelain", "--untracked-files=all"), "use a clean checkout")
    head = git("rev-parse", "--verify", "HEAD")
    require(re.fullmatch("[0-9a-f]{40}", head), "invalid Git revision")
    return head


def source_files(head):
    native.verify()
    files = {"LICENSE": (ROOT / "LICENSE").read_bytes()}
    directory = native.SDK / "licenses"
    for name in native.notices(directory):
        files[f"{NOTICES}/native/{name}"] = (directory / name).read_bytes()
    pin = blood.pin()
    compiler = Path.home() / ".blood/toolchains" / ("v" + pin)
    blood.verify_release(compiler, pin)
    for name in BLOOD_NOTICES:
        files[f"{NOTICES}/blood/{name}"] = (compiler / name).read_bytes()
    package = (ROOT / "lib/package.blood").read_text()
    versions = re.findall(r'^\s*version:\s*"(\d+\.\d+\.\d+)"\s*$', package, re.M)
    require(len(versions) == 1 and f'"{ARCHIVE[3:-2]}"' in package, "package or ABI changed")
    container = (ROOT / "Containerfile").read_text()
    bases = re.findall(r"^ARG BASE=(\S+@sha256:[a-f0-9]{64})$", container, re.M)
    require(len(bases) == 1, "pin the image base")
    sources = native.pins()["sources"]
    for item in sources.values():
        item["use"] = "archive input" if item["archives"] else "fetched, no archive selected"
        item["license"] = "MIT" if item["license_sha256"] else "NOASSERTION"
    manifest = dict(
        format=1,
        project="azure_iot",
        version=versions[0],
        revision=head,
        license="Apache-2.0",
        distribution="project source and notices only",
        target="linux-amd64",
        blood=dict(
            version=pin,
            archive_sha256=blood.ARCHIVE,
            tree_sha256=blood.TREE,
            origin="https://github.com/anomalyco/blood",
            license="MIT",
            use="compiler and standard library",
        ),
        native=dict(
            archive=ARCHIVE,
            abi=3,
            stamp=native.STAMP.strip(),
            inputs_sha256=native.inputs_digest(),
            sources=sources,
            cmake=list(native.BUILD_OPTIONS),
            order=list(native.LIBRARIES),
            adapter=["edge.o", "invoke.o"],
        ),
        tools=[
            "Git",
            "CMake",
            "GNU Make",
            "GNU binutils",
            "C compiler",
            "Clang",
            "LLD",
            "Python",
            "OpenSSL CLI",
        ],
        runtime=["glibc", "libcurl with OpenSSL", "OpenSSL", "libuuid"],
        optional_module_base=bases[0],
        notices={name: digest(data) for name, data in sorted(files.items())},
    )
    files["DEPENDENCIES.json"] = encode(manifest)
    return files


def members(archive):
    # MRI ar preserves duplicate object names, especially in the two logging libraries.
    names = output("ar", "t", archive).splitlines()
    require(
        names and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*\.o", n) for n in names),
        "empty archive or unexpected member name",
    )
    occurrences = Counter()
    with tempfile.TemporaryDirectory() as directory:
        for name in names:
            occurrences[name] += 1
            output("ar", "xN", str(occurrences[name]), archive, name, cwd=directory)
            path = Path(directory) / name
            yield name, digest(path.read_bytes())
            path.unlink()


def archive_evidence(prefix):
    target = prefix / "lib" / ARCHIVE
    expected = Counter()
    inputs = {}
    for lib in native.LIBRARIES:
        path = prefix / "sdk/lib" / f"lib{lib}.a"
        objects = list(members(path))
        expected.update(objects)
        inputs[lib] = {"sha256": digest(path.read_bytes()), "members": objects}
    actual = list(members(target))
    remaining = Counter(actual)
    for member in ("edge.o", "invoke.o"):
        matches = [pair for pair in actual if pair[0] == member]
        require(len(matches) == 1, "missing or repeated adapter object")
        del remaining[matches[0]]
    require(remaining == expected, "combined archive differs from its inputs")
    return {"sha256": digest(target.read_bytes()), "members": actual, "inputs": inputs}


def needed(exe, *, allow_empty=False):
    listing = output("readelf", "-d", exe)
    names = sorted(re.findall(r"\(NEEDED\).*?\[([A-Za-z0-9_.+-]+)\]", listing))
    require(
        (names or allow_empty) and len(names) == listing.count("(NEEDED)"),
        "invalid dynamic dependencies",
    )
    return names


def applications():
    lines = [
        line
        for line in (ROOT / "Containerfile").read_text().splitlines()
        if line.startswith("COPY --from=build") and line.endswith("/opt/module/")
    ]
    require(len(lines) == 1, "review the module image application list")
    names = re.findall(r"/src/dist/([a-z][a-z0-9_-]*)\b", lines[0])
    require(
        names and len(names) == lines[0].count("/src/dist/") and len(names) == len(set(names)),
        "unexpected module application names",
    )
    return names


def installed_files(folder):
    require(folder.is_dir() and not folder.is_symlink(), "invalid inventory directory")
    files = {}
    for path in folder.rglob("*"):
        require(not path.is_symlink(), "symlink in inventory")
        if not path.is_dir():
            require(path.is_file(), "unexpected inventory entry")
            files[path.relative_to(folder).as_posix()] = path.read_bytes()
    return files


def verify(folder, files):
    require(
        installed_files(folder) == files, "missing, extra or changed inventory files or notices"
    )


def stage(folder, files):
    require(not folder.exists() and not folder.is_symlink(), "choose an unused output directory")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        root = Path(tmp) / "inventory"
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        verify(root, files)
        root.rename(folder)


def resolved_paths(listing):
    paths = {}
    for line in listing.splitlines():
        if line.strip().startswith("linux-vdso.so."):
            continue  # Supplied by the kernel, with no backing file.
        match = re.fullmatch(r"\s*(?:(\S+) => )?(/\S+) \(0x[a-f0-9]+\)\s*", line)
        require(match, "unresolved ELF input")
        name, path = match.groups()
        soname = Path(name or path).name
        require(soname not in paths, "ambiguous ELF input")
        paths[soname] = Path(path)
    require(paths, "unresolved ELF inputs")
    return paths


def resolve_elf(exe):
    # Both staging and verification require trusted binaries. Never run ldd on downloads.
    required = needed(exe)
    paths = resolved_paths(output("ldd", exe))
    loaders = re.findall(r"Requesting program interpreter: (/\S+)\]", output("readelf", "-l", exe))
    require(len(loaders) == 1, "missing ELF interpreter")
    interpreter = Path(loaders[0]).name
    links = {name: needed(path, allow_empty=True) for name, path in paths.items()}
    pending = [*required, interpreter]
    reached = set()
    while pending:
        name = pending.pop()
        if name not in reached:
            require(name in links, "unresolved ELF dependency")
            reached.add(name)
            pending.extend(links[name])
    require(reached == paths.keys(), "unexplained ELF dependency")
    return dict(
        sha256=blood.digest(exe).hex(),
        needed=required,
        interpreter=interpreter,
        links=links,
        resolved={name: blood.digest(path).hex() for name, path in paths.items()},
    )


def image_evidence(ref, head, manifest):
    def podman(*args):
        return output("podman", "--remote=false", *args)

    data = json.loads(podman("image", "inspect", ref))[0]
    require(
        (data["Os"], data["Architecture"], data["Config"]["User"])
        == ("linux", "amd64", "10001:10001")
        and (data["Config"].get("Labels") or {}).get(REVISION) == head,
        "image platform, user or revision differs",
    )
    image_id = data["Id"]
    require(
        re.fullmatch("[a-f0-9]{64}", image_id)
        and re.fullmatch("sha256:[a-f0-9]{64}", data["Digest"]),
        "missing image identity",
    )

    def inspect(*args):
        return podman(
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=all",
            "--http-proxy=false",
            "--entrypoint=/bin/sh",
            image_id,
            "-ec",
            *args,
        )

    installed = inspect(
        r"""dpkg-query -W -f='${db:Status-Status}\t${Package}\t${Version}\t${Architecture}\n'"""
    )
    packages = []
    for line in sorted(installed.splitlines()):
        state, name, version, arch = line.split("\t")
        if state == "installed":
            packages.append(dict(name=name, version=version, architecture=arch))
    require(
        {"libssl3t64", "libcurl4t64", "libuuid1", "libc6"} <= {p["name"] for p in packages},
        "missing module runtime package",
    )
    hashes = inspect("cd /usr/share/doc/azure_iot && find . -type f -exec sha256sum {} +")
    actual = {
        name.removeprefix("./"): checksum
        for checksum, name in (line.split(maxsplit=1) for line in hashes.splitlines())
    }
    expected = {
        name.removeprefix(NOTICES + "/"): checksum for name, checksum in manifest["notices"].items()
    }
    require(expected == actual, "image notice mismatch")
    apps = {}
    for name in inspect("cd /opt/module && ls -1").splitlines():
        require(re.fullmatch(r"[a-z0-9_-]+", name), "unexpected module binary")
        result = inspect('sha256sum "$1" && ldd "$1"', "sh", "/opt/module/" + name)
        hashes, listing = result.split("\n", 1)
        paths = resolved_paths(listing)
        owners = inspect(
            'for path do dpkg-query -S "$(readlink -f "$path")"; done', "sh", *paths.values()
        ).splitlines()
        installed_ids = {p["name"] + ":" + p["architecture"] for p in packages}
        resolved = {}
        for library, owner in zip(paths, owners, strict=True):
            package = owner.split(": ", 1)[0]
            require(package in installed_ids, "unexpected library package")
            resolved[library] = package
        apps[name] = dict(sha256=hashes.split()[0], resolved=resolved)
    require(set(apps) == set(applications()), "unexpected module contents")
    return dict(id=image_id, digest=data["Digest"], packages=packages, binaries=apps)


def cyclonedx(manifest, audit):
    components = []
    links = []

    def component(ref, kind, name, *, version=None, checksum=None, use=None, license_id=None):
        item = {"type": kind, "name": name, "bom-ref": ref}
        if version:
            item["version"] = version
        if checksum:
            item["hashes"] = [{"alg": "SHA-256", "content": checksum}]
        if use:
            item["properties"] = [{"name": "azure_iot:role", "value": use}]
        if license_id:
            item["licenses"] = [{"license": {"id": license_id}}]
        components.append(item)

    def dependencies(ref, others):
        links.append({"ref": ref, "dependsOn": sorted(others)})

    revision = manifest["revision"]
    component(
        "project", "library", "azure_iot", version=manifest["version"], license_id="Apache-2.0"
    )
    project = components.pop()
    project["properties"] = [{"name": "azure_iot:revision", "value": revision}]
    component(
        "blood",
        "application",
        "Blood",
        version=manifest["blood"]["version"],
        checksum=manifest["blood"]["archive_sha256"],
        use="build tool and standard library",
        license_id="MIT",
    )
    component(
        "adapter",
        "file",
        ARCHIVE,
        checksum=audit["archive"]["sha256"],
        use="combined static archive",
    )
    inputs = []
    sources = []
    for path, source in manifest["native"]["sources"].items():
        if not source["archives"]:
            continue
        source_ref = "source:" + path
        sources.append(source_ref)
        component(
            source_ref,
            "library",
            source["origin"].split("/")[-1].removesuffix(".git"),
            version=source["revision"],
            license_id="MIT",
            use="static input source",
        )
        for name in source["archives"]:
            ref = "archive:" + name
            inputs.append(ref)
            component(
                ref, "file", f"lib{name}.a", checksum=audit["archive"]["inputs"][name]["sha256"]
            )
            dependencies(ref, [source_ref])
    dependencies("adapter", inputs)
    resolved = {}
    shared_links = {}
    products = ["adapter"]
    for name, binary in audit["binaries"].items():
        ref = "host:" + name
        products.append(ref)
        component(ref, "application", name, checksum=binary["sha256"], use="local example")
        for soname, checksum in binary["resolved"].items():
            require(
                resolved.setdefault(soname, checksum) == checksum, "inconsistent shared libraries"
            )
            libs = binary["links"][soname]
            require(shared_links.setdefault(soname, libs) == libs, "inconsistent ELF links")
        direct = {*binary["needed"], binary["interpreter"]}
        dependencies(ref, ["adapter", "blood", *("system:" + lib for lib in direct)])
    for name, checksum in sorted(resolved.items()):
        component("system:" + name, "library", name, checksum=checksum, use="resolved host runtime")
        dependencies("system:" + name, ["system:" + lib for lib in shared_links[name]])
    if "image" in audit:
        image = audit["image"]
        products.append("image")
        component("image", "container", "azure_iot module", checksum=image["digest"].split(":")[1])
        packaged = []
        for package in image["packages"]:
            ref = "deb:" + package["name"] + ":" + package["architecture"]
            component(
                ref,
                "library",
                package["name"],
                version=package["version"],
                use="installed Ubuntu package",
            )
            packaged.append(ref)
        for name, binary in image["binaries"].items():
            ref = "image:" + name
            component(ref, "application", name, checksum=binary["sha256"], use="image executable")
            runtime = {"deb:" + owner for owner in binary["resolved"].values()}
            dependencies(ref, ["blood", *sources, *runtime])
            packaged.append(ref)
        dependencies("image", packaged)
    dependencies("project", products)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {"component": project},
        "components": components,
        "dependencies": links,
    }


def compiled_files(files, image=None):
    manifest = json.loads(files["DEPENDENCIES.json"])
    audit = dict(
        revision=manifest["revision"],
        archive=archive_evidence(native.PREFIX),
        binaries={name: resolve_elf(ROOT / "dist" / name) for name in applications()},
    )
    if image:
        audit["image"] = image_evidence(image, manifest["revision"], manifest)
    return {"BUILD.json": encode(audit), "SBOM.cdx.json": encode(cyclonedx(manifest, audit))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "verify"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--compiled", action="store_true")
    parser.add_argument("--image", help="include a locally built, revision-labelled module")
    args = parser.parse_args()
    head = checkout()
    files = source_files(head)
    if args.compiled or args.image:
        if args.action == "stage":
            subprocess.run(["make", "sdk-build"], cwd=ROOT, check=True)
        files.update(compiled_files(files, args.image))
    require(head == checkout(), "candidate changed while inspecting dependencies")
    if args.action == "stage":
        stage(args.output, files)
    verify(args.output, files)
    print(f"Verified {len(files)} inventory and notice files for {head}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"Inventory check failed — {exc}")
