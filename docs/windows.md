# Develop on Windows AMD64

Build the Blood SDK and run native Windows executables against disposable
peers. You can edit and test a module without WSL, Docker, an Edge installation
or Azure credentials. Build the deployment artifact on [Linux AMD64](quickstart.md).

## Prepare a trusted checkout

Use 64-bit PowerShell 7 on Windows x64 where trusted local scripts are
allowed, or use the [Visual Studio prompt](#use-the-visual-studio-prompt).
Choose a short local checkout path such as `C:\dev\iot` and keep
`127.0.0.1:8883` free for the tests. Install these
[Blood for Windows](https://github.com/anomalyco/blood/blob/v0.0.30/docs/windows-bootstrap.md)
and SDK prerequisites.

- Git for Windows and 64-bit CPython 3.11–3.14 with `python.exe` on PATH.
- Visual Studio or Build Tools with x64 MSVC, the Windows SDK, CMake and
  Ninja. The [PowerShell script](../tools/windows.ps1) loads the x64 developer
  shell automatically. You can also start in one.
- LLVM with `clang.exe`, `lld-link.exe` and `llvm-lib.exe` together. The
  script looks under `Program Files\LLVM\bin` and on PATH. Set `BLOOD_CC`
  to an absolute Clang path to select a different [supported pair](toolchain.md#setup).
- An `openssl.exe` CLI on PATH for the disposable test certificates.
  The SDK links its own OpenSSL build.
- [vcpkg](https://learn.microsoft.com/en-us/vcpkg/get_started/get-started)
  on PATH or at `VCPKG_ROOT`. To use the same checkout as CI, choose a new
  directory and run the following commands once.

```powershell
$env:VCPKG_ROOT = 'C:\dev\vcpkg'
git clone --depth 1 --branch 2026.10.16 https://github.com/microsoft/vcpkg.git $env:VCPKG_ROOT
& "$env:VCPKG_ROOT\bootstrap-vcpkg.bat" -disableMetrics
```

From the SDK root, run setup once and verify the examples.

```powershell
.\tools\windows.ps1 setup
.\tools\windows.ps1 verify
```

Setup downloads and verifies the pinned Blood 0.0.30 Windows release under
`$HOME\.blood\toolchains\v0.0.30`, checks the packaged skill and copies it
into the ignored local skill directory. It builds the pinned Azure C SDK with
OpenSSL and the built-in HTTP adapter. The [vcpkg manifest](../tools/windows/vcpkg.json)
selects curl with OpenSSL for `x64-windows-static-md`. The Windows patches
mark unused logging inputs and store the logger initialization result in
the [C SDK](../tools/windows/azure-sdk.patch) and [shared utility](../tools/windows/c-utility.patch).
Logging stays disabled and MSVC treats warnings as errors. Native dependencies, their licenses
and the combined `azure_iot_edge_v3.lib` stay under `dist\native-windows`.

### Use the Visual Studio prompt

If local PowerShell scripts are restricted, the x64 Native Tools Command
Prompt for Visual Studio can run the same Python tools. Put LLVM, vcpkg and
the other prerequisites on PATH. From the SDK root, run the first four
commands once. Repeat the remaining commands after editing.

```bat
python -I -X utf8 -B -W error tools\blood_toolchain.py setup
python -I -X utf8 -B -W error tools\blood_toolchain.py sync
python -I -X utf8 -B -W error tools\blood_toolchain.py doctor
python -I -X utf8 -B -W error tools\native.py setup
python -I -X utf8 -B -W error tools\native.py adapter
python -E -s -X utf8 -B -W error tools\check_sdk.py --build-only
python -E -s -X utf8 -B -W error tools\verify_edge.py --case environment --case lost-ack --case forward
```

## Edit and test

Run one command at a time. Only setup needs network access.

| Command | What it checks |
| --- | --- |
| `.\tools\windows.ps1 build` | Rebuilds the adapter, tests the native queue, checks and lints the workspace, runs release tests, compares public signatures and builds the examples in `dist`. |
| `.\tools\windows.ps1 verify` | Builds and replays invalid configuration, lost acknowledgment, forwarding, signing recovery, twins, inbound methods and HTTPS invocation. This is the default action. |
| `.\tools\windows.ps1 check` | Runs the compiler smoke test and the full SDK suite, including a separate Git consumer, diagnostics, actual retry timers, stalled workloads and certificate rotation. Allow about 12 minutes after setup. |

For a focused replay after building, select cases from the
[verification guide](../.agents/skills/verify-azure-iot-sdk-blood/SKILL.md).

```powershell
python -E -s -B tools/verify_edge.py --case environment --case lost-ack --case forward
```

Open the printed JSON file under `dist\verification`. A lost acknowledgment
leaves the output unconfirmed. The next case checks a 256-byte message and
metadata, then acknowledges the output. The report names the host, workload
transport, revision, binary hashes and per-case outcomes. A peer acknowledgment
proves neither routing nor cloud ingestion.

### Use a separate Blood project

From a clean committed SDK checkout, run `.\tools\windows.ps1 build`.
In the same PowerShell session, create a separate project and a bare copy
of the SDK. Copying lets the original checkout path contain spaces. Use a
private `$env:TEMP` directory with a simple ASCII path without spaces for
this example. Blood 0.0.30 rejects percent escapes in local Git URLs.

```powershell
$sdk = (Get-Location).Path
$rev = git rev-parse HEAD
$env:LIB = "$sdk\dist\native-windows\lib;$env:LIB"
if (!$env:BLOOD_CC) {
    $default = "$env:ProgramFiles\LLVM\bin\clang.exe"
    $env:BLOOD_CC = if (Test-Path $default) { $default } else { (Get-Command clang.exe).Source }
}
$env:PATH = "$(Split-Path -Parent $env:BLOOD_CC);$env:PATH"
$env:BLOOD_TOOLCHAIN = 'local'
$blood = "$HOME\.blood\toolchains\v0.0.30\bin\blood.exe"
$work = New-Item -ItemType Directory (Join-Path $env:TEMP ([guid]::NewGuid()))
git clone --quiet --bare $sdk "$work\source.git"
$repo = ([uri]"$work\source.git").AbsoluteUri
Set-Location $work
& $blood new filter
Set-Location filter
Copy-Item "$sdk\examples\filter\main.blood" main.blood
& $blood pkg add $repo --rev $rev --path lib --name azure_iot --caps Env --allow-ffi
& $blood pkg lock
& $blood pkg fetch
& $blood pkg fetch --offline
& $blood build --release --frozen -o "$work\filter.exe"
Set-Location $sdk
python -E -s -B tools/verify_edge.py --filter "$work\filter.exe" --case forward
```

The [grants](client.md#use-as-a-git-dependency) permit reading the environment
and executing native code. Inspect both sources first. Keep the bare copy
while using that local Git URL. For a shared lockfile, use a reachable
repository at the same full commit. Rebuild the library when changing revisions.

## Local limits and troubleshooting

- Run the examples through the driver with synthetic data. The Windows
  workload peer supplies test trust and signing responses over plain HTTP
  at `http://127.0.0.1:<port>` on a temporary port. Only decimal ports
  1–65535 without leading zeros are accepted. The gateway must be
  `127.0.0.1`. MQTT and HTTPS still check the certificate and host. Loopback
  does not authenticate the workload service. Use a trusted local machine.
- Linux retains its Unix workload socket requirement. The Edge deployment,
  installer, container, release and repository checks still run on Linux.
- If setup rejects a stale native build, inspect and move aside
  `dist\native-windows` and rerun setup. If Blood verification fails, inspect
  the existing installation or local skill before moving it aside.
- The automated Git consumer uses a [short path](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getshortpathnamew)
  when needed. If the volume has no usable short name, set `TMP` and `TEMP`
  for this session to a private local directory with a simple path.
- If port 8883 is occupied, leave that listener alone. Use an isolated
  Windows machine or wait until the port is free, then rerun verification.
