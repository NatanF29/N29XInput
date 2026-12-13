<#
.SYNOPSIS
    Builds a single-file Windows executable (dist\xinput-bridge.exe) via PyInstaller.

.DESCRIPTION
    Packages xinput-bridge using PyInstaller (--onefile --windowed --uac-admin),
    bundling JSON profiles, CustomTkinter assets, ViGEm/vgamepad binaries, hidapi,
    and pynput Windows backends into dist\xinput-bridge.exe.

.PARAMETER PythonExe
    Path to the Python interpreter to use. Defaults to "python" (or active .venv).

.PARAMETER InstallDeps
    Installs runtime requirements and PyInstaller before building.

.EXAMPLE
    .\scripts\build_exe.ps1
    .\scripts\build_exe.ps1 -InstallDeps
#>

[CmdletBinding()]
param(
    [string]$PythonExe = "",
    [switch]$InstallDeps
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

if (-not $PythonExe) {
    $venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        $PythonExe = $venvPython
    }
    else {
        $PythonExe = "python"
    }
}

Write-Host "=== xinput-bridge PyInstaller Build ===" -ForegroundColor Green
Write-Host "RepoRoot : $RepoRoot"
Write-Host "Python   : $PythonExe"

if ($InstallDeps) {
    Write-Host "[*] Installing runtime dependencies and PyInstaller..." -ForegroundColor Cyan
    $env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = "true"
    & $PythonExe -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $PythonExe -m pip install -r (Join-Path $RepoRoot "requirements.txt") pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

& $PythonExe -m PyInstaller --version 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller is not installed for '$PythonExe'. Re-run with -InstallDeps or install 'pyinstaller'."
    exit 1
}

$pyInstallerArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--uac-admin",
    "--name", "xinput-bridge",
    "--paths", $RepoRoot,
    "--add-data", "src/profiles;src/profiles",
    "--collect-all", "customtkinter",
    "--collect-all", "vgamepad",
    "--collect-all", "hid",
    "--hidden-import", "pynput.keyboard._win32",
    "--hidden-import", "pynput.mouse._win32",
    "--hidden-import", "pygame",
    "src/main.py"
)

Write-Host "[*] Running PyInstaller..." -ForegroundColor Cyan
& $PythonExe @pyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE."
}

$exePath = Join-Path $RepoRoot "dist\xinput-bridge.exe"
if (-not (Test-Path $exePath)) {
    throw "Expected output executable not found at '$exePath'."
}

$hash = (Get-FileHash -Path $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
$hashFile = "$exePath.sha256"
"$hash  xinput-bridge.exe" | Out-File -FilePath $hashFile -Encoding ascii -NoNewline

$sizeMb = [Math]::Round(((Get-Item $exePath).Length / 1MB), 2)
Write-Host "[OK] Build succeeded: $exePath ($sizeMb MB)" -ForegroundColor Green
Write-Host "[OK] SHA256: $hash ($hashFile)" -ForegroundColor Green
