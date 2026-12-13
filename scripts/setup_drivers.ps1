<#
.SYNOPSIS
    Checks and installs ViGEmBus and HidHide drivers required by xinput-bridge.

.DESCRIPTION
    Verifies whether Nefarius ViGEmBus and Nefarius HidHide are installed on Windows.
    Missing drivers are installed via winget (ViGEm.ViGEmBus and Nefarius.HidHide),
    with an automatic fallback to official GitHub Releases if winget is unavailable
    or fails. Detects pending reboot conditions and warns the user when a restart
    is required.

.PARAMETER CheckOnly
    Only checks driver installation status and reboot state without installing anything.

.PARAMETER ForceGitHub
    Skips winget and downloads installers directly from official Nefarius GitHub Releases.

.EXAMPLE
    .\scripts\setup_drivers.ps1
    .\scripts\setup_drivers.ps1 -CheckOnly
#>

[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$ForceGitHub
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-PendingReboot {
    $rebootPaths = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"
    )
    foreach ($path in $rebootPaths) {
        if (Test-Path $path) {
            return $true
        }
    }

    $sessionMgr = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager"
    if (Test-Path $sessionMgr) {
        $prop = Get-ItemProperty -Path $sessionMgr -Name "PendingFileRenameOperations" -ErrorAction SilentlyContinue
        if ($null -ne $prop -and $prop.PendingFileRenameOperations) {
            return $true
        }
    }

    return $false
}

function Get-ViGEmBusStatus {
    $drivers = @(Get-CimInstance -ClassName Win32_PnPSignedDriver -ErrorAction SilentlyContinue |
        Where-Object {
            $_.DeviceName -match "ViGEm" -or
            $_.HardwareID -match "Nefarius\\ViGEmBus|Root\\ViGEmBus" -or
            ($_.DriverProviderName -match "Nefarius" -and $_.InfName -and $_.DeviceName -match "Gamepad|ViGEm")
        })

    $service = Get-Service -Name "ViGEmBus" -ErrorAction SilentlyContinue
    $pnp = @(Get-PnpDevice -ErrorAction SilentlyContinue |
        Where-Object { $_.FriendlyName -match "ViGEm" -or $_.InstanceId -match "VIGEM" })

    $installed = ($drivers.Count -gt 0) -or ($null -ne $service) -or ($pnp.Count -gt 0)
    $version = if ($drivers.Count -gt 0) { ($drivers | Select-Object -First 1).DriverVersion } else { $null }

    return [PSCustomObject]@{
        Name      = "ViGEmBus"
        Installed = $installed
        Version   = $version
        Service   = if ($service) { $service.Status.ToString() } else { "NotFound" }
    }
}

function Get-HidHideStatus {
    $cliCandidates = @(
        "$env:ProgramFiles\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe",
        "$env:ProgramFiles\Nefarius Software Solutions\HidHide\HidHideCLI.exe",
        "${env:ProgramFiles(x86)}\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe"
    )
    $cliPath = $cliCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

    $drivers = @(Get-CimInstance -ClassName Win32_PnPSignedDriver -ErrorAction SilentlyContinue |
        Where-Object {
            $_.DeviceName -match "HidHide" -or
            $_.HardwareID -match "Nefarius\\HidHide"
        })

    $service = Get-Service -Name "HidHide", "HidHideWatchdog.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    $installed = ($drivers.Count -gt 0) -or ($null -ne $cliPath)
    $version = if ($drivers.Count -gt 0) { ($drivers | Select-Object -First 1).DriverVersion } else { $null }

    return [PSCustomObject]@{
        Name      = "HidHide"
        Installed = $installed
        Version   = $version
        CliPath   = $cliPath
        Service   = if ($service) { $service.Status.ToString() } else { "NotFound" }
    }
}

function Install-ViaWinget {
    param(
        [Parameter(Mandatory)][string]$PackageId,
        [Parameter(Mandatory)][string]$DisplayName
    )

    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        return $null
    }

    Write-Host "[*] Installing $DisplayName via winget ($PackageId)..." -ForegroundColor Cyan
    & $winget.Source install --id $PackageId --exact --accept-package-agreements --accept-source-agreements
    $code = $LASTEXITCODE

    if ($code -eq 0 -or $code -eq 3010 -or $code -eq 1641) {
        return $code
    }

    Write-Warning "winget install for $DisplayName exited with code $code. Falling back to GitHub Releases..."
    return $null
}

function Install-FromGitHubRelease {
    param(
        [Parameter(Mandatory)][string]$Repo,
        [Parameter(Mandatory)][string]$AssetPattern,
        [Parameter(Mandatory)][string]$DisplayName
    )

    $apiUrl = "https://api.github.com/repos/$Repo/releases/latest"
    Write-Host "[*] Querying latest GitHub release for $DisplayName ($Repo)..." -ForegroundColor Cyan

    $headers = @{
        "User-Agent" = "xinput-bridge-setup"
        "Accept"     = "application/vnd.github+json"
    }
    $release = Invoke-RestMethod -Uri $apiUrl -Headers $headers -TimeoutSec 30

    $asset = $release.assets | Where-Object { $_.name -match $AssetPattern } | Select-Object -First 1
    if (-not $asset) {
        throw "Could not find an installer asset matching '$AssetPattern' in $Repo release $($release.tag_name)."
    }

    $downloadPath = Join-Path $env:TEMP $asset.name
    Write-Host "[*] Downloading $($asset.name) ($($release.tag_name))..." -ForegroundColor Cyan
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $downloadPath -TimeoutSec 120

    try {
        if ($downloadPath -like "*.msi") {
            $proc = Start-Process -FilePath "msiexec.exe" -ArgumentList @("/i", "`"$downloadPath`"", "/qn", "/norestart") -Wait -PassThru
        }
        else {
            # Nefarius installers (ViGEmBus/HidHide) support quiet flags without forcing reboot.
            $proc = Start-Process -FilePath $downloadPath -ArgumentList @("/quiet", "/norestart") -Wait -PassThru
        }
        return $proc.ExitCode
    }
    finally {
        if (Test-Path $downloadPath) {
            Remove-Item $downloadPath -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "=== xinput-bridge Driver Verification ===" -ForegroundColor Green

$vigem = Get-ViGEmBusStatus
$hidhide = Get-HidHideStatus

$vigemVersionText = if ($vigem.Version) { $vigem.Version } else { "N/A" }
$hidhideVersionText = if ($hidhide.Version) { $hidhide.Version } else { "N/A" }
$hidhideCliText = if ($hidhide.CliPath) { $hidhide.CliPath } else { "NotFound" }

Write-Host ("ViGEmBus : Installed={0} | Version={1} | Service={2}" -f $vigem.Installed, $vigemVersionText, $vigem.Service)
Write-Host ("HidHide  : Installed={0} | Version={1} | CLI={2}" -f $hidhide.Installed, $hidhideVersionText, $hidhideCliText)

if ($vigem.Installed -and $hidhide.Installed) {
    Write-Host "[OK] Both ViGEmBus and HidHide are already installed." -ForegroundColor Green
    if (Test-PendingReboot) {
        Write-Warning "Windows has a pending reboot. Please restart your PC to ensure kernel drivers are active."
    }
    exit 0
}

if ($CheckOnly) {
    Write-Warning "One or more required drivers are missing (CheckOnly specified, skipping installation)."
    exit 1
}

if (-not (Test-IsAdministrator)) {
    Write-Error "Administrator privileges are required to install ViGEmBus/HidHide. Please re-run PowerShell as Administrator."
    exit 5
}

$needsReboot = $false

if (-not $vigem.Installed) {
    $exitCode = $null
    if (-not $ForceGitHub) {
        $exitCode = Install-ViaWinget -PackageId "ViGEm.ViGEmBus" -DisplayName "ViGEmBus"
    }
    if ($null -eq $exitCode) {
        $exitCode = Install-FromGitHubRelease -Repo "nefarius/ViGEmBus" -AssetPattern "ViGEmBus.*\.(exe|msi)$" -DisplayName "ViGEmBus"
    }
    if ($exitCode -eq 3010 -or $exitCode -eq 1641) {
        $needsReboot = $true
    }
    elseif ($exitCode -ne 0) {
        throw "ViGEmBus installation failed with exit code $exitCode."
    }
    Write-Host "[OK] ViGEmBus installed." -ForegroundColor Green
}

if (-not $hidhide.Installed) {
    $exitCode = $null
    if (-not $ForceGitHub) {
        $exitCode = Install-ViaWinget -PackageId "Nefarius.HidHide" -DisplayName "HidHide"
    }
    if ($null -eq $exitCode) {
        $exitCode = Install-FromGitHubRelease -Repo "nefarius/HidHide" -AssetPattern "HidHide.*x64.*\.(exe|msi)$" -DisplayName "HidHide"
    }
    if ($exitCode -eq 3010 -or $exitCode -eq 1641) {
        $needsReboot = $true
    }
    elseif ($exitCode -ne 0) {
        throw "HidHide installation failed with exit code $exitCode."
    }
    # HidHide registers a HID upper class filter driver, which requires a reboot to attach to existing HID stacks.
    $needsReboot = $true
    Write-Host "[OK] HidHide installed." -ForegroundColor Green
}

if ($needsReboot -or (Test-PendingReboot)) {
    Write-Warning "IMPORTANT: A Windows restart is required before ViGEmBus/HidHide driver changes take full effect."
}
else {
    Write-Host "[OK] Driver setup completed with no reboot required." -ForegroundColor Green
}
