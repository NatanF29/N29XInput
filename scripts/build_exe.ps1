<#
.SYNOPSIS
    Builds a single-file portable Windows executable (dist\N29XInput.exe) via PyInstaller.

.DESCRIPTION
    Generates N29XInput icon assets if missing and packages the application using
    PyInstaller (--onefile --windowed --uac-admin), bundling JSON profiles, icons,
    CustomTkinter assets, ViGEm/vgamepad binaries, hidapi, pygame, and pystray.

.PARAMETER PythonExe
    Path to the Python interpreter to use. Defaults to active .venv or "python".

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

Write-Host "=== N29XInput PyInstaller Build ===" -ForegroundColor Green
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

$icoPath = Join-Path $RepoRoot "assets\n29xinput.ico"
$pngPath = Join-Path $RepoRoot "assets\n29xinput.png"
if (-not (Test-Path $icoPath) -or -not (Test-Path $pngPath)) {
    Write-Host "[*] Generating N29XInput icon assets..." -ForegroundColor Cyan
    & $PythonExe (Join-Path $RepoRoot "scripts\generate_icon.py")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[*] Ensuring official ViGEmBus and HidHide installers are present in assets\drivers..." -ForegroundColor Cyan
& (Join-Path $PSScriptRoot "fetch_drivers.ps1")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$pyInstallerArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--uac-admin",
    "--name", "N29XInput",
    "--icon", $icoPath,
    "--paths", $RepoRoot,
    "--add-data", "src/profiles;src/profiles",
    "--add-data", "assets;assets",
    "--collect-all", "customtkinter",
    "--collect-all", "vgamepad",
    "--collect-all", "hid",
    "--hidden-import", "pygame",
    "--hidden-import", "pystray._win32",
    "--hidden-import", "PIL._tkinter_finder",
    "src/main.py"
)

Write-Host "[*] Running PyInstaller..." -ForegroundColor Cyan
& $PythonExe @pyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE."
}

$exePath = Join-Path $RepoRoot "dist\N29XInput.exe"
if (-not (Test-Path $exePath)) {
    throw "Expected output executable not found at '$exePath'."
}

$hash = (Get-FileHash -Path $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
$hashFile = "$exePath.sha256"
"$hash  N29XInput.exe" | Out-File -FilePath $hashFile -Encoding ascii -NoNewline

$sizeMb = [Math]::Round(((Get-Item $exePath).Length / 1MB), 2)
Write-Host "[OK] Build succeeded: $exePath ($sizeMb MB)" -ForegroundColor Green
Write-Host "[OK] SHA256: $hash ($hashFile)" -ForegroundColor Green
