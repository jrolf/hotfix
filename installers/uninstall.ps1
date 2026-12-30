# Remove the Hotfix program on Windows (PowerShell 5.1+ and 7+).
# Keeps $env:USERPROFILE\.hotfix (credentials and chats) unless --purge is passed.
#
# Usage:
#   irm https://hotfixcoder.com/uninstall.ps1 -OutFile uninstall.ps1
#   powershell -NoProfile -File .\uninstall.ps1 --yes
#   powershell -NoProfile -File .\uninstall.ps1 --yes --purge
$ErrorActionPreference = "Stop"

$yes = $args -contains "--yes"
$purge = $args -contains "--purge"
$dry = $args -contains "--dry-run"
$help = ($args -contains "--help") -or ($args -contains "-h")

if ($help) {
    Write-Host "Usage: uninstall.ps1 [--yes] [--dry-run] [--purge]"
    Write-Host "Remove the Hotfix program. ~/.hotfix is kept unless --purge is set."
    Write-Host "A later install without --purge wakes up with the same credentials and chats."
    exit 0
}

foreach ($arg in $args) {
    if ($arg -notin @("--yes", "--purge", "--dry-run", "--help", "-h")) {
        Write-Host "Unknown option: $arg"
        exit 2
    }
}

$profileHome = $env:USERPROFILE
if (-not $profileHome) {
    $profileHome = $env:HOME
}
$dataDir = $env:HOTFIX_HOME
if (-not $dataDir) {
    $dataDir = Join-Path $profileHome ".hotfix"
}
$uvTool = Join-Path $profileHome ".local\share\uv\tools\hotfix-coder"
$pipxVenv = Join-Path $profileHome ".local\pipx\venvs\hotfix-coder"
$localBin = Join-Path $profileHome ".local\bin"
$shimNames = @("hotfix", "hfx", "hotfix.exe", "hfx.exe")

Write-Host "Hotfix uninstall"
Write-Host "Program removal:"
$planned = $false
if (Test-Path $uvTool) {
    Write-Host "  uv tool uninstall hotfix-coder"
    $planned = $true
}
if (Test-Path $pipxVenv) {
    Write-Host "  pipx uninstall hotfix-coder"
    $planned = $true
}
if (Get-Command brew -ErrorAction SilentlyContinue) {
    Write-Host "  brew uninstall hotfix (only when the hotfix formula is installed)"
    $planned = $true
}
if (-not $planned) {
    Write-Host "  no packaged install found under $profileHome"
}

Write-Host "Shims:"
$shimFound = $false
foreach ($name in $shimNames) {
    $shim = Join-Path $localBin $name
    if (Test-Path $shim) {
        Write-Host "  $shim"
        $shimFound = $true
    }
}
if (-not $shimFound) {
    Write-Host "  none"
}

if ($purge) {
    Write-Host "User data to delete:"
    Write-Host "  $dataDir"
} else {
    Write-Host "User data kept: $dataDir"
}
Write-Host "Left in place: uv, the Python runtime, shell startup files, and any source checkout."

if ($dry) {
    Write-Host "Dry run. Nothing was removed."
    exit 0
}

if (-not $yes) {
    Write-Host "Nothing was removed. Re-run with: --yes"
    exit 2
}

# The routines scheduler is a scheduled task, so it would outlive the program.
$routines = "com.hotfix.routines"
if (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue) {
    if (Get-ScheduledTask -TaskName $routines -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $routines -Confirm:$false
        Write-Host "Removed the routines scheduler."
    }
    $tickScript = Join-Path $dataDir "routines\tick.vbs"
    if (Test-Path $tickScript) {
        Remove-Item -Force $tickScript
    }
}

if ((Test-Path $uvTool) -and (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Running: uv tool uninstall hotfix-coder"
    uv tool uninstall hotfix-coder
}

if ((Test-Path $pipxVenv) -and (Get-Command pipx -ErrorAction SilentlyContinue)) {
    Write-Host "Running: pipx uninstall hotfix-coder"
    pipx uninstall hotfix-coder
}

if (Get-Command brew -ErrorAction SilentlyContinue) {
    & brew list --formula hotfix 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Running: brew uninstall hotfix"
        brew uninstall hotfix
    }
}

foreach ($name in $shimNames) {
    $shim = Join-Path $localBin $name
    if (Test-Path $shim) {
        Remove-Item -Force $shim
        Write-Host "Removed shim: $shim"
    }
}

if (-not $purge) {
    Write-Host "User data kept: $dataDir"
    Write-Host "Left in place: uv, the Python runtime, shell startup files, and any source checkout."
    exit 0
}

$resolvedHome = [System.IO.Path]::GetFullPath($profileHome)
$resolvedData = [System.IO.Path]::GetFullPath($dataDir)
if ($resolvedData -eq $resolvedHome -or $resolvedData -eq [System.IO.Path]::GetPathRoot($resolvedData)) {
    Write-Error "Refused to delete $dataDir"
    exit 1
}
if (Test-Path $dataDir) {
    Remove-Item -Recurse -Force $dataDir
    Write-Host "Deleted user data: $dataDir"
} else {
    Write-Host "User data already absent: $dataDir"
}

Write-Host "Left in place: uv, the Python runtime, shell startup files, and any source checkout."
exit 0
