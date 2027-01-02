# Run from a trusted Windows checkout. See docs/windows.md for prerequisites.
param(
    [ValidateSet('setup', 'build', 'verify', 'check')]
    [string] $Action = 'verify'
)
$ErrorActionPreference = 'Stop'

if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Use 64-bit PowerShell on Windows AMD64.'
}

# Reuse a configured x64 developer shell, or load the installed C++ tools.
if ($env:VSCMD_ARG_TGT_ARCH -ne 'x64') {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (!(Test-Path $vswhere)) { throw 'Install Visual Studio C++ build tools and the Windows SDK.' }
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (!$vs) { throw 'Install the Visual Studio x64 C++ tools.' }
    & "$vs\Common7\Tools\Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
}
if ($env:VSCMD_ARG_TGT_ARCH -ne 'x64' -or !$env:LIB -or !$env:INCLUDE) {
    throw 'Use an x64 Visual Studio developer shell with the Windows SDK.'
}

function Invoke-SdkTool([string] $Tool) {
    [string[]] $isolation = if ($Tool -in 'blood_toolchain', 'native') { '-I' } else { '-E', '-s' }
    & python.exe @isolation -X utf8 -B -W error -u "$PSScriptRoot\$Tool.py" @args
    if ($LASTEXITCODE -ne 0) { throw "$Tool failed with exit code $LASTEXITCODE." }
}

$originalPath = $env:PATH
try {
    if ($env:BLOOD_CC) {
        $llvm = Split-Path -Parent (Get-Command $env:BLOOD_CC -CommandType Application).Source
        $env:PATH = "$llvm;$env:PATH"
    } elseif (Test-Path "$env:ProgramFiles\LLVM\bin\clang.exe") {
        $env:PATH = "$env:ProgramFiles\LLVM\bin;$env:PATH"
    }
    if ($Action -eq 'setup') {
        if ($env:VCPKG_ROOT) { $env:PATH = "$env:VCPKG_ROOT;$env:PATH" }
        foreach ($tool in 'git', 'cmake', 'ninja', 'vcpkg', 'cl', 'clang', 'lld-link', 'llvm-lib', 'openssl') {
            if (!(Get-Command "$tool.exe" -ErrorAction SilentlyContinue)) {
                throw "Missing $tool.exe. See docs/windows.md for prerequisites."
            }
        }
        Invoke-SdkTool blood_toolchain setup
        Invoke-SdkTool blood_toolchain sync
        Invoke-SdkTool blood_toolchain doctor
        Invoke-SdkTool native setup
        return
    }

    if ($Action -eq 'check') { Invoke-SdkTool blood_toolchain smoke }
    Invoke-SdkTool native adapter
    if ($Action -eq 'check') {
        Invoke-SdkTool check_sdk
        Invoke-SdkTool check_rotation
    } else {
        Invoke-SdkTool check_sdk --build-only
        if ($Action -eq 'verify') {
            Invoke-SdkTool verify_edge --case environment --case lost-ack --case forward `
                --case signer-recovery --case twins --case methods --case invoke
        }
    }
} finally {
    $env:PATH = $originalPath
}
