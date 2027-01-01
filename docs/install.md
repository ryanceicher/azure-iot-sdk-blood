# Install a pinned source revision

Use Linux AMD64 with an x86-64-v3 CPU. Install the [native build tools and
libraries](../CONTRIBUTING.md#trusted-setup), including the libcurl development
package that supplies `curl-config`. The compiler and adapter run local code.
Review the source revision and its dependencies before enabling FFI.
Use a user-owned directory on a filesystem that permits execution. No root
access or global SDK install is needed.

## Prepare the adapter

Choose a reviewed, published **full commit ID** from the project. The
example prompts for it. Keep this ID with the application. The development
package is 0.1.0 and the archive ABI is v3. A version number alone cannot
identify a development build.

```sh
set -eu
printf 'Reviewed 40-character commit ID: '
read -r rev
repo=https://github.com/ryanceicher/azure-iot-sdk-blood.git
prefix="$HOME/.local/azure-iot/$rev"
work=$(mktemp -d)
git clone --no-checkout "$repo" "$work/sdk"
git -C "$work/sdk" checkout --detach "$rev"
test "$(git -C "$work/sdk" rev-parse HEAD)" = "$rev"
cd "$work/sdk"
make setup-blood doctor
python3 -E -s -B tools/install_adapter.py --rev "$rev" --prefix "$prefix"
```

[Installation](../tools/install_adapter.py) requires a clean checkout. It
builds the pinned Azure C SDK and adapter from a fresh export, links an ABI
probe, then installs a dedicated directory. Inspect `adapter.json` for the
source revision, Blood pin, package version, target, native build stamp,
Azure C SDK revision, ABI and archive SHA-256. The prefix also holds the
[checker](../tools/check_adapter.py), project license and upstream licenses.
Rerunning the command verifies the existing prefix without replacing files.
These checks detect mix-ups and corruption. They assume the source, build
host and installation directory are trusted.

## Create a consumer

Continue in the same shell. Use the Clang and LLD pair displayed by the
[doctor](toolchain.md). Set `BLOOD_CC` to the reported Clang path if it is
outside the default search path. The package manager needs the environment
and native code grants. Its Git source path is `lib`.

```sh
blood="$HOME/.blood/toolchains/v0.0.30/blood"
export BLOOD_TOOLCHAIN=local
cd "$work"
"$blood" new filter
cd filter
cp ../sdk/examples/filter/main.blood main.blood
"$blood" pkg add "$repo" --rev "$rev" --path lib --name azure_iot --caps Env --allow-ffi
"$blood" pkg lock
"$blood" pkg fetch
LIBRARY_PATH=$(python3 -I -B "$prefix/check_adapter.py" --rev "$rev")
export LIBRARY_PATH
"$blood" build --release --frozen -o "$work/filter-app"
(cd ../sdk && python3 -E -s -B tools/verify_edge.py --filter "$work/filter-app" --case forward)
```

The loopback peer should print `Passed forward`. Keep the application's
`package.blood` and `package.lock` together. Save the project before removing
the temporary directory. The SDK build tree is disposable.

## Rebuild offline

Keep the compiler, fetched package cache, development libraries and
installed prefix. Run from the consumer with the same variables. Check
the command's exit status before exporting its result. The checker prints
only the library directory on success. Its default input is Blood 0.0.30's
generated `package.lock` in the current directory.

```sh
set -eu
mv "$work/sdk" "$work/sdk-aside"
cp package.lock "$work/before.lock"
"$blood" pkg fetch --offline
LIBRARY_PATH=$(python3 -I -B "$prefix/check_adapter.py" --rev "$rev")
export LIBRARY_PATH
"$blood" build --release --frozen -o "$work/filter-offline"
cmp "$work/before.lock" package.lock
```

- **Missing library or link failure.** Verify the prefix and the checker
  exit status. Set `LIBRARY_PATH` for this build only. Check curl, OpenSSL
  and UUID development libraries and the CPU and system library versions
  on the target.
- **Wrong pin, target, ABI or changed bytes.** Stop before linking. Verify
  the intended revision and source URL. Inspect the old prefix and move
  it aside. Reinstall from that clean revision into a new directory. Never
  rename an archive to satisfy a different ABI.
- **Upgrade.** Select a reviewed commit, install alongside the old one,
  update the Git revision in the consumer manifest, regenerate and review
  the lock, fetch, check and rebuild. Rerun the loopback smoke test. A
  static executable retains its old adapter until relinked.
- **Remove.** Unset `LIBRARY_PATH`. Once no build needs the old pin, remove
  only its dedicated directory under `$HOME/.local/azure-iot/`. The compiler
  and Blood package cache are shared and remain installed.
