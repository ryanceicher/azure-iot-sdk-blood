"""Build the pinned C SDK in a private prefix and link the local adapter."""

import argparse
import configparser
import fcntl
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from hashlib import sha256
from json import dumps, loads
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = ROOT / "dist/native"
SDK = PREFIX / "sdk"
REVISION = "97cb2a98767a101d7bfeb51436bd838727d7eef1"
ORIGIN = "https://github.com/Azure/azure-iot-sdk-c.git"
# Increment for a change to the CMake configuration or installation layout.
PATCH = ROOT / "tools/restore-topics.patch"
STAMP = (
    f"{REVISION} linux-amd64 mqtt-edge-openssl-1 {hashlib.sha256(PATCH.read_bytes()).hexdigest()}\n"
)
LIBRARIES = (
    "iothub_client_mqtt_transport",
    "umqtt",
    "iothub_client",
    "parson",
    "prov_auth_client",
    "hsm_security_client",
    "uhttp",
    "aziotsharedutil",
    "c_logging_v2",
    "c_logging_v2_core",
    "macro_utils_c",
)

BUILD_OPTIONS = (
    "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_INSTALL_LIBDIR=lib",
    "-Duse_edge_modules=ON",
    "-Duse_mqtt=ON",
    "-Duse_openssl=ON",
    "-Duse_amqp=OFF",
    "-Duse_prov_client=OFF",
    "-Dbuild_service_client=OFF",
    "-Dbuild_provisioning_service_client=OFF",
    "-Dskip_samples=ON",
    "-Dno_logging=ON",
    "-Ddont_use_uploadtoblob=ON",
    "-DHAS_OPENSSL3=OFF",
)
CATALOG = ROOT / "tools/native-pins.json"


def pins():
    catalog = loads(CATALOG.read_bytes())
    sources = catalog["sources"]
    if sources["."]["revision"] != REVISION or sources["."]["origin"] != ORIGIN:
        raise ValueError("update native-pins.json for the selected Azure C SDK")
    if sorted(name for item in sources.values() for name in item["archives"]) != sorted(LIBRARIES):
        raise ValueError("every native library needs exactly one source")
    return catalog


def inputs_digest():
    inputs = dict(catalog=pins(), options=BUILD_OPTIONS, libraries=LIBRARIES, stamp=STAMP)
    return sha256(dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def notices(directory):
    catalog = pins()
    expected = {"thirdpartynotice.txt": catalog["third_party_notice_sha256"]}
    for name, item in catalog["sources"].items():
        digest = item["license_sha256"]
        if digest is not None:
            expected[str(Path(name) / "LICENSE")] = digest
        elif item["archives"]:
            raise ValueError("missing license for a selected archive")
    for name, digest in expected.items():
        path = directory / name
        if (
            path.is_symlink()
            or not path.is_file()
            or sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise ValueError(f"missing or stale SDK notice {name}. Rebuild the native prefix")
    return expected


def verify_sources(source):
    links = {}
    listing = subprocess.check_output(["git", "ls-tree", "-r", "HEAD"], cwd=source, text=True)
    for line in listing.splitlines():
        if line.startswith("160000 "):
            metadata, path = line.split("\t")
            links[path] = metadata.split()[2]
    expected = {k: v["revision"] for k, v in pins()["sources"].items() if k != "."}
    config = configparser.ConfigParser(interpolation=None)
    config.read(source / ".gitmodules")
    origins = {item["path"]: item["url"] for item in (config[k] for k in config.sections())}
    if links != expected or origins != {
        k: v["origin"] for k, v in pins()["sources"].items() if k != "."
    }:
        raise ValueError("update native-pins.json for the current gitlinks and origins")


def run(*args, cwd=ROOT, **kwargs):
    subprocess.run(args, cwd=cwd, check=True, **kwargs)


def verify():
    stamp = SDK / "revision"
    if not stamp.is_file() or stamp.read_text() != STAMP:
        raise ValueError("run make setup-native with the matching SDK revision")
    inputs = SDK / "inputs.sha256"
    if not inputs.is_file() or inputs.read_text() != inputs_digest() + "\n":
        raise ValueError(
            "SDK build inputs changed. Move the prefix aside and run make setup-native"
        )
    notices(SDK / "licenses")
    for name in LIBRARIES:
        if not (SDK / "lib" / f"lib{name}.a").is_file():
            raise ValueError(f"missing {name} archive in {SDK}. Move the incomplete prefix aside")


def setup():
    if SDK.exists():
        verify()
        return
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        source = Path(work) / "source"
        build = Path(work) / "build"
        stage = Path(work) / "prefix"
        run("git", "init", "-q", "-b", "sdk-source", source)
        run("git", "fetch", "-q", "--no-tags", "--depth=1", ORIGIN, REVISION, cwd=source)
        run("git", "checkout", "-q", "--detach", REVISION, cwd=source)
        verify_sources(source)
        # Only the pinned top-level gitlinks. The build does not need nested test repos.
        run("git", "submodule", "update", "-q", "--init", "--depth=1", "--jobs=4", cwd=source)
        status = subprocess.check_output(["git", "submodule", "status"], cwd=source)
        if any(not line.startswith(b" ") for line in status.splitlines()):
            raise ValueError("a submodule differs from the pinned Azure C SDK")
        # Apply to the disposable pinned tree only. The prefix stamp also
        # binds the fix so a previous transport cannot be silently relinked.
        run("git", "apply", "--index", PATCH, cwd=source)
        # The upstream CSR generator is unrelated to module SAS and requires an
        # older OpenSSL API. Select its upstream compatibility stub, retaining
        # OpenSSL peer and hostname verification in the actual TLS transport.
        run(
            "cmake",
            "-S",
            source,
            "-B",
            build,
            f"-DCMAKE_INSTALL_PREFIX={stage}",
            *BUILD_OPTIONS,
        )
        run("cmake", "--build", build, "--target", "install", "--parallel", "4")
        # Retain licenses beside the local installation, never the checkout or credentials.
        for name in notices(source):
            path = source / name
            target = stage / "licenses" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        (stage / "revision").write_text(STAMP)
        (stage / "inputs.sha256").write_text(inputs_digest() + "\n")
        stage.rename(SDK)
    verify()


def compile_c(*args):
    # Upstream installs its private transport and authorization headers flat,
    # but the former still includes the latter via internal/.
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        internal = Path(work) / "internal"
        internal.mkdir()
        name = "iothub_client_authorization.h"
        (internal / name).symlink_to(SDK / "include/azureiot" / name)
        run(
            os.environ.get("CC", "cc"),
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Wpedantic",
            "-Werror",
            "-fPIC",
            "-O2",
            "-isystem",
            SDK / "include",
            "-isystem",
            work,
            *args,
        )


def check_queue():
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        program = Path(work) / "check-queue"
        compile_c(
            "-UNDEBUG",
            ROOT / "tests/native_queue.c",
            PREFIX / "lib/libazure_iot_edge_v3.a",
            "-lcurl",
            "-lssl",
            "-lcrypto",
            "-luuid",
            "-lm",
            "-lrt",
            "-pthread",
            "-o",
            program,
        )
        run(program, cwd=work, env={}, timeout=10)
    print("Native queue preserves reserved results and refuses inputs after overflow")


def adapter():
    verify()
    lib = PREFIX / "lib"
    lib.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        stage = Path(work)
        for name in ("edge", "invoke"):
            compile_c("-c", ROOT / f"lib/native/{name}.c", "-o", stage / f"{name}.o")
        # The fetched Blood package links one versioned archive. Keep the
        # transitive library names and header search paths out of the consumer.
        archive = "libazure_iot_edge_v3.a"
        commands = [f"CREATE {archive}", "ADDMOD edge.o", "ADDMOD invoke.o"]
        commands.extend(f"ADDLIB ../sdk/lib/lib{name}.a" for name in LIBRARIES)
        run("ar", "-M", input="\n".join([*commands, "SAVE", "END", ""]), text=True, cwd=stage)
        (stage / archive).replace(lib / archive)
    print(f"Azure IoT C SDK {REVISION[:12]} and adapter ready. LIBRARY_PATH={lib}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("setup", "adapter"))
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise ValueError("the native adapter requires Linux AMD64")
    PREFIX.mkdir(parents=True, exist_ok=True)
    with (PREFIX / "build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "setup":
            setup()
        adapter()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Native setup failed — {exc}")
