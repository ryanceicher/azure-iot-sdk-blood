"""Build the pinned C SDK in a private prefix and link the local adapter."""

import argparse
import configparser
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
WINDOWS = sys.platform == "win32"
PREFIX = ROOT / ("dist/native-windows" if WINDOWS else "dist/native")
SDK = PREFIX / "sdk"
REVISION = "97cb2a98767a101d7bfeb51436bd838727d7eef1"
ORIGIN = "https://github.com/Azure/azure-iot-sdk-c.git"
# Increment for a change to the CMake configuration or installation layout.
PATCH = ROOT / "tools/restore-topics.patch"
TARGET = "windows-amd64" if WINDOWS else "linux-amd64"
STAMP = (
    f"{REVISION} {TARGET} mqtt-edge-openssl-1 {hashlib.sha256(PATCH.read_bytes()).hexdigest()}\n"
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
    "-DHAS_OPENSSL3=ON" if WINDOWS else "-DHAS_OPENSSL3=OFF",
)
CATALOG = ROOT / "tools/native-pins.json"
MANIFEST = ROOT / "tools/windows/vcpkg.json"
WINDOWS_PATCHES = {
    ".": ROOT / "tools/windows/azure-sdk.patch",
    "c-utility": ROOT / "tools/windows/c-utility.patch",
}
TRIPLET = "x64-windows-static-md"
DEPS = PREFIX / "dependencies" / TRIPLET
WINDOWS_LIBS = ("libcurl.lib", "libssl.lib", "libcrypto.lib", "zs.lib")
ADAPTER = "azure_iot_edge_v3.lib" if WINDOWS else "libazure_iot_edge_v3.a"
if WINDOWS:
    BUILD_OPTIONS += (
        "-G",
        "Ninja",
        "-DCMAKE_C_COMPILER=cl",
        "-DCMAKE_CXX_COMPILER=cl",
        # Use the SDK's built-in HTTP adapter so WinHTTP does not pull in
        # a second TLS backend alongside OpenSSL.
        "-Duse_builtin_httpapi=ON",
        "-Duse_schannel=OFF",
        "-DOPENSSL_USE_STATIC_LIBS=TRUE",
        # Blood's LLD needs COFF objects rather than MSVC link-time IR.
        "-Duse_ltcg=OFF",
    )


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
    if WINDOWS:
        inputs.update(
            triplet=TRIPLET,
            manifest=loads(MANIFEST.read_bytes()),
            libs=WINDOWS_LIBS,
            patches={
                name: sha256(p.read_bytes()).hexdigest() for name, p in WINDOWS_PATCHES.items()
            },
        )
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


def archives():
    for name in LIBRARIES:
        yield SDK / "lib" / (f"{name}.lib" if WINDOWS else f"lib{name}.a")
    if WINDOWS:
        for name in WINDOWS_LIBS:
            yield DEPS / "lib" / name


def verify():
    setup_command = r".\tools\windows.ps1 setup" if WINDOWS else "make setup-native"
    stamp = SDK / "revision"
    if not stamp.is_file() or stamp.read_text() != STAMP:
        raise ValueError(f"run {setup_command} with the matching SDK revision")
    inputs = SDK / "inputs.sha256"
    if not inputs.is_file() or inputs.read_text() != inputs_digest() + "\n":
        raise ValueError(f"SDK build inputs changed. Move the prefix aside and run {setup_command}")
    notices(SDK / "licenses")
    for archive in archives():
        if not archive.is_file():
            raise ValueError(f"missing {archive}. Move the incomplete prefix aside")


def setup():
    if SDK.exists():
        verify()
        return
    options = list(BUILD_OPTIONS)
    git = ["git"]
    if WINDOWS:
        run(
            "vcpkg",
            "install",
            "--disable-metrics",
            f"--x-manifest-root={MANIFEST.parent}",
            f"--x-install-root={DEPS.parent}",
            f"--triplet={TRIPLET}",
        )
        # FindOpenSSL's MSVC suffix conventions differ from vcpkg's.
        options.extend(
            [
                f"-DOPENSSL_INCLUDE_DIR:PATH={DEPS / 'include'}",
                f"-DLIB_EAY_RELEASE:FILEPATH={DEPS / 'lib/libcrypto.lib'}",
                f"-DSSL_EAY_RELEASE:FILEPATH={DEPS / 'lib/libssl.lib'}",
            ]
        )
        # Keep the pinned license bytes and patch context intact on Git for Windows.
        git.extend(["-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "core.longpaths=true"])
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        source = Path(work) / "source"
        build = Path(work) / "build"
        stage = Path(work) / "prefix"
        run("git", "init", "-q", "-b", "sdk-source", source)
        run("git", "fetch", "-q", "--no-tags", "--depth=1", ORIGIN, REVISION, cwd=source)
        run(*git, "checkout", "-q", "--detach", REVISION, cwd=source)
        verify_sources(source)
        # Only the pinned top-level gitlinks. The build does not need nested test repos.
        run(*git, "submodule", "update", "-q", "--init", "--depth=1", "--jobs=4", cwd=source)
        status = subprocess.check_output(["git", "submodule", "status"], cwd=source)
        if any(not line.startswith(b" ") for line in status.splitlines()):
            raise ValueError("a submodule differs from the pinned Azure C SDK")
        # Apply to the disposable pinned tree only. The prefix stamp also
        # binds the fix so a previous transport cannot be silently relinked.
        run(*git, "apply", "--index", PATCH, cwd=source)
        if WINDOWS:
            # With logging off, SDK macros discard inputs and expand
            # logger initialization to 0. Keep MSVC /W4 /WX on both the
            # 14.44 and 14.52 toolsets without enabling native logging.
            for directory, patch in WINDOWS_PATCHES.items():
                run(*git, "apply", "--index", patch, cwd=source / directory)
        # Use the pinned OpenSSL 3 implementation on Windows. Linux keeps the
        # existing compatibility stub for the unused CSR generator.
        run(
            "cmake",
            "-S",
            source,
            "-B",
            build,
            f"-DCMAKE_INSTALL_PREFIX={stage}",
            *options,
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
        shutil.copyfile(SDK / "include/azureiot" / name, internal / name)
        if WINDOWS:
            cc = os.environ.get("BLOOD_CC", "clang.exe")
            flags = [
                "-fms-runtime-lib=dll",
                "-DCURL_STATICLIB",
                "-isystem",
                DEPS / "include",
            ]
        else:
            cc = os.environ.get("CC", "cc")
            flags = ["-fPIC"]
        run(
            cc,
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Wpedantic",
            "-Werror",
            *flags,
            "-O2",
            "-isystem",
            SDK / "include",
            "-isystem",
            work,
            *args,
        )


def check_queue():
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        program = Path(work) / ("check-queue.exe" if WINDOWS else "check-queue")
        libs = (
            [
                "-fuse-ld=lld",
                "-lws2_32",
                "-ladvapi32",
                "-lcrypt32",
                "-lbcrypt",
                "-lrpcrt4",
                "-liphlpapi",
                "-luser32",
                "-ldbghelp",
            ]
            if WINDOWS
            else ["-lcurl", "-lssl", "-lcrypto", "-luuid", "-lm", "-lrt", "-pthread"]
        )
        compile_c(
            "-UNDEBUG",
            ROOT / "tests/native_queue.c",
            PREFIX / "lib" / ADAPTER,
            *libs,
            "-o",
            program,
        )
        run(
            program,
            cwd=work,
            env={"SystemRoot": os.environ["SystemRoot"]} if WINDOWS else {},
            timeout=10,
        )
    print("Native queue preserves reserved results and refuses inputs after overflow")


def adapter():
    verify()
    lib = PREFIX / "lib"
    lib.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=PREFIX) as work:
        stage = Path(work)
        objects = []
        for name in ("edge", "invoke"):
            obj = stage / f"{name}.o"
            compile_c("-c", ROOT / f"lib/native/{name}.c", "-o", obj)
            objects.append(obj)
        # The fetched Blood package links one versioned archive. Keep the
        # transitive library names and header search paths out of the consumer.
        if WINDOWS:
            run("llvm-lib", f"/out:{ADAPTER}", *objects, *archives(), cwd=stage)
        else:
            commands = [f"CREATE {ADAPTER}", "ADDMOD edge.o", "ADDMOD invoke.o"]
            commands.extend(f"ADDLIB ../sdk/lib/lib{name}.a" for name in LIBRARIES)
            run("ar", "-M", input="\n".join([*commands, "SAVE", "END", ""]), text=True, cwd=stage)
        (stage / ADAPTER).replace(lib / ADAPTER)
    variable = "LIB" if WINDOWS else "LIBRARY_PATH"
    print(f"Azure IoT C SDK {REVISION[:12]} and adapter ready. {variable}={lib}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("setup", "adapter"))
    args = parser.parse_args()
    if (platform.system(), platform.machine()) not in {
        ("Linux", "x86_64"),
        ("Windows", "AMD64"),
    } or sys.maxsize <= 2**32:
        raise ValueError("the native adapter requires Linux or Windows AMD64 and 64-bit Python")
    PREFIX.mkdir(parents=True, exist_ok=True)
    with (PREFIX / "build.lock").open("a") as lock:
        if WINDOWS:
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "setup":
            setup()
        adapter()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Native setup failed — {exc}")
