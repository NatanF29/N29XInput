<#
.SYNOPSIS
    Downloads official Nefarius ViGEmBus and HidHide installers into assets\drivers\ for bundling.

.DESCRIPTION
    Fetches the latest official installers from GitHub Releases (nefarius/ViGEmBus
    and nefarius/HidHide) into assets\drivers\ so PyInstaller can embed them inside
    the portable N29XInput.exe.
#>

[CmdletBinding()]
param(
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DriversDir = Join-Path $RepoRoot "assets\drivers"
New-Item -ItemType Directory -Force -Path $DriversDir | Out-Null

$headers = @{
    "User-Agent" = "N29XInput-build"
    "Accept"     = "application/vnd.github+json"
}

$targets = @(
    @{
        Name       = "ViGEmBus"
        Repo       = "nefarius/ViGEmBus"
        Pattern    = "^ViGEmBus_.*\.(exe|msi)$"
        LocalGlob  = "ViGEmBus_*.exe"
    },
    @{
        Name       = "HidHide"
        Repo       = "nefarius/HidHide"
        Pattern    = "^HidHide_.*_x64\.(exe|msi)$"
        LocalGlob  = "HidHide_*_x64.exe"
    }
)

foreach ($target in $targets) {
    $existing = @(Get-ChildItem -Path $DriversDir -Filter $target.LocalGlob -ErrorAction SilentlyContinue)
    if (-not $Force -and $existing.Count -gt 0) {
        Write-Host "[OK] $($target.Name) installer already cached: $($existing[0].Name)" -ForegroundColor Green
        continue
    }

    $apiUrl = "https://api.github.com/repos/$($target.Repo)/releases/latest"
    Write-Host "[*] Fetching latest $($target.Name) release from $($target.Repo)..." -ForegroundColor Cyan
    $release = Invoke-RestMethod -Uri $apiUrl -Headers $headers -TimeoutSec 30
    $asset = $release.assets | Where-Object { $_.name -match $target.Pattern } | Select-Object -First 1
    if (-not $asset) {
        throw "Could not find $($target.Name) installer matching '$($target.Pattern)' in $($target.Repo)."
    }

    foreach ($old in $existing) {
        Remove-Item $old.FullName -Force -ErrorAction SilentlyContinue
    }

    $outPath = Join-Path $DriversDir $asset.name
    Write-Host "[*] Downloading $($asset.name) ($([Math]::Round($asset.size / 1MB, 2)) MB)..." -ForegroundColor Cyan
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $outPath -TimeoutSec 120
    Write-Host "[OK] Saved $outPath" -ForegroundColor Green
}
