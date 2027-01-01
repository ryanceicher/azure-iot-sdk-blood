# Build a module image on Linux AMD64

Use a Linux AMD64 machine with x86-64-v3 instructions, rootless Podman
(tested with 6.2.1), user namespaces, Git, GNU tar and Python 3.11 or newer.
Build natively. The build needs network access to Ubuntu, the pinned Blood
release and the pinned Azure C SDK with its submodules. Use public sources
and a clean Git export. Keep host binaries, environment files, build caches,
deployment settings, credentials and private keys outside the context.

For an Edge deployment, choose a [supported Edge 1.6 host](https://learn.microsoft.com/en-us/azure/iot-edge/support)
such as Ubuntu Server 24.04 AMD64 with the required CPU features. Check
host support separately from the image. The module uses the host kernel
and CPU and its own loader and libraries. This loopback check exercises
local containers only. It does not provision a device or verify Edge routing.

## Build from source

Run from the checkout of the reviewed revision. Inspect the
[Containerfile](../Containerfile) and the [context exclusions](../.dockerignore)
before building. Run the following as a shell script.

```sh
set -eu
context=$(mktemp -d)
trap 'rm -rf -- "$context"' EXIT
git rev-parse HEAD
git archive --format=tar HEAD >"$context/source.tar"
tar -xf "$context/source.tar" -C "$context"
rm "$context/source.tar"
test ! -e "$context/dist"
cd "$context"
podman build --layers --target peer -t localhost/blood-peer .
podman build --layers --target module -t localhost/blood-module .
python3 -I -B tools/check_image.py localhost/blood-module localhost/blood-peer
```

All stages use the Ubuntu 24.04 index at
`sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a`.
The tested image floor is glibc 2.39. The build pairs Clang and LLD 18.
The module installs libcurl4t64, libssl3t64 and libuuid1 with their
transitive dependencies. Ubuntu security updates can change package
versions and the resulting image digest. Record the source commit, base
digest, module digest and dependency list for each run. Retest all stages
when refreshing the base.

The build runs `readelf -d` on filter, methods, invoke and worker. Each needs
libm.so.6, libc.so.6, libcurl.so.4, libssl.so.3, libcrypto.so.3 and
libuuid.so.1. Use a fresh build without the layer cache to see this output
again. The final stage runs `ldd` inside the image and contains no compiler.
A host build linked to OpenSSL 4 needs a different runtime. Never rename
a library, supply a host loader or mount a developer library directory
to satisfy a missing dependency.

## Interpret the smoke test

[The check](../tools/check_image.py) removes libcurl.so.4 in a throwaway
writable layer and requires a loader error with exit 127. It then runs
the intact image with a read-only root filesystem and no capabilities.
Each case has its own network namespace with loopback only. The peer
binds the usual TLS ports 8883 and 443 inside that namespace. The module
shares that network and gets a read-only mount of the temporary workload
socket directory. Both processes run as UID and GID 10001, mapped to the
invoking user. Only the peer has the TLS key. A real device must grant
the module user directory traversal and socket connection access through
its workload socket mount. Keep the socket private.

Expect JSON with both image identities, resolved libraries and two results.

- `forward` checks input acknowledgment, one 256-byte output with its
  properties and the peer acknowledgment. The filter is the default command.
- `invoke` runs `/opt/module/invoke device leaf probe '{}'`. The fixture
  checks one authenticated HTTPS request. The application returns status
  200 and a null payload.

Use the entry point `/opt/module/worker` for the [long-running example](../examples/worker/README.md).
The verifier uses local images only and removes its temporary containers
and socket directory. Remove the two local image tags with `podman rmi`
when finished. No registry push is required.
