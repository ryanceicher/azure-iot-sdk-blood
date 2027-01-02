# Blood development environment

The [workspace](../workspace.blood) pins Blood 0.0.30 on Linux AMD64 and
for [local development on Windows AMD64](windows.md). The following commands
cover Linux.
Use a host that meets the [compiler requirements](https://github.com/anomalyco/blood/blob/v0.0.30/README.md#L54-L59).
The compiler runs on a development machine. Match the module's CPU, loader
and runtime libraries to the gateway. See the [first-run guide](quickstart.md)
for separate local and deployment checks.

## Setup

From a trusted worktree, after [installing repository tools](../CONTRIBUTING.md#trusted-setup),
run the following commands in order.

```sh
make setup-blood
make doctor
make sync-blood-skill
make blood-check
```

`make setup-blood` verifies an existing distribution or downloads the official
Linux x86-64 archive into a temporary directory. It verifies the release
checksum and unpacked files before installing into `~/.blood/toolchains/v0.0.30`.
It leaves the global default and shell configuration alone. If the contents
differ, investigate and move the old directory aside before reinstalling.

Use the Blood launcher if you have it. Otherwise invoke the compiler directly
at `~/.blood/toolchains/v0.0.30/blood`. Unset any `BLOOD_TOOLCHAIN` override
before using the launcher. The Make targets read the workspace pin, verify the
corresponding release and set `BLOOD_TOOLCHAIN=local` for its subprocesses so
even the version probe stays on that release.

On Ubuntu 24.04 install `clang-18` and `lld-18`.
The doctor reports the actual paths. Set `BLOOD_CC` to an absolute Clang path
to select another installed pair. Use matching major versions with `ld.lld`
beside the resolved Clang executable. Avoid Clang 23.1.0–23.1.6 due to the
[optimized-build warning](https://github.com/anomalyco/blood/blob/c28f09053cb2fdabfd3bd6ee6aa8222ad3614309/compiler/drive_core/toolchain/link_toolchain.blood#L682-L693).

The official skill lives under `share/skill` in the release. The optional sync
copies it, including references, examples, signatures and the MIT license, to
the ignored `.agents/skills/blood/` directory. A stale local copy fails the
doctor. Move it aside before syncing again. Read the skill before working in
Blood, then run `blood guide`, `blood guide list` and `blood --version`.

## What the smoke test proves

`make blood-check` generates a
temporary package with `blood new` and isolates its home, caches and credentials.
It creates a lockfile, fetches dependencies, checks offline availability,
and runs frozen check, lint, test and release build commands in sequence.
The gate rejects diagnostics, lint advice, cached verdicts, missing tests and
changes to the lock. It also executes the binary and checks its exact output.
The sample has zero third-party dependencies. It tests the compiler only.

## Checking the module package

The workspace includes [azure_iot](../lib/package.blood), the
[filter](../examples/filter/package.blood), a
[method receiver](../examples/methods/package.blood),
[a caller](../examples/invoke/package.blood), a
[long-running worker](../examples/worker/package.blood) and a
[scenario application](../tests/module/package.blood).
Run `make setup-native` once after installing the
[native prerequisites](../CONTRIBUTING.md#trusted-setup). The setup downloads
source and builds the private prefix. `make native` rebuilds the local adapter
offline. If the pinned revision or build configuration changes, inspect and
move aside the old `dist/native/sdk` before rerunning setup.

`make sdk-build` rebuilds the adapter, [checks callback ordering](../tests/native_queue.c),
checks, lints and runs the workspace
tests in release mode, compares the public signatures and builds the examples
and scenario application. `make sdk-check` also resolves a disposable Git package with
an isolated home and package cache, checks the grants and removes access to
the source. It verifies that a consumer cannot read the private handle,
clone a client, reuse a closed client or leave one unconsumed, then builds
offline and runs the [local scenarios](client.md).

`make check` combines `make repository-check`, `make blood-check` and
`make sdk-check`. CI runs the repository checks, Linux SDK checks and
Windows development checks separately. Project toolchain commands share a per-user lock
across worktrees. Run manual compiler commands one at a time.

## Updating the pin

Review the release's migration guidance, compiler resources and packaged skill.
Use `blood toolchain use` in a disposable workspace to inspect the generated pin.
Verify the published archive digest and calculate the tree digest from that
archive with the [installer](../tools/blood_toolchain.py). Update both together.
Prove a clean installation and a deliberate corruption failure. Refresh ignored
skills and rerun the complete check before proposing the update.
