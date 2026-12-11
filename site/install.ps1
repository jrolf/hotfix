# Hotfix Coder zero-prerequisite installer for Windows (PowerShell 5.1+ and 7+).
# Usage: irm https://hotfixcoder.com/install.ps1 | iex
#        powershell -NoProfile -File .\install.ps1 --without-studio
$ErrorActionPreference = "Stop"

$WithoutStudio = $args -contains "--without-studio"
if (($args -contains "--help") -or ($args -contains "-h")) {
    Write-Host "Usage: install.ps1 [--without-studio]"
    Write-Host "Install Hotfix Coder and Hotfix Studio."
    Write-Host "Pass --without-studio on a headless machine to leave the browser IDE out."
    Write-Host "Run 'hotfix' for the terminal, or 'hotfix studio' for the browser IDE."
    exit 0
}
foreach ($arg in $args) {
    if ($arg -notin @("--without-studio", "--help", "-h")) {
        Write-Host "Unknown option: $arg"
        exit 2
    }
}

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {
}

$PackageName = "hotfix-coder"
$PythonVersion = "3.12"

function Refresh-SessionPath {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $localBin = Join-Path $env:USERPROFILE ".local\bin"
    $cargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
    $parts = @($localBin, $cargoBin, $userPath, $machinePath) | Where-Object { $_ -and $_.Trim() -ne "" }
    $env:Path = ($parts -join ";")
}

Write-Host "Installing $PackageName for Windows..."
Refresh-SessionPath

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv runtime manager (handles Python $PythonVersion automatically)..."
    $env:UV_PRINT_QUIET = "1"
    irm https://astral.sh/uv/install.ps1 | iex
    Refresh-SessionPath
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv was installed, but could not be found on PATH. Open a new PowerShell window and re-run."
}

Write-Host "Installing $PackageName into an isolated Python $PythonVersion environment..."
uv tool install --python $PythonVersion --upgrade $PackageName
# Standalone CPython from uv has no system zoneinfo database. thoughtflow needs it at startup.
$ToolPython = Join-Path $env:USERPROFILE ".local\share\uv\tools\$PackageName\Scripts\python.exe"
if (-not (Test-Path $ToolPython)) {
    $ToolPython = Join-Path $env:USERPROFILE ".local\share\uv\tools\$PackageName\bin\python"
}
if (Test-Path $ToolPython) {
    uv pip install --python $ToolPython tzdata
}
if ($WithoutStudio) {
    # Studio ships with hotfix-coder. Remove it from this tool environment and
    # remember the choice in the data directory so 'hotfix update' can repeat it.
    if (Test-Path $ToolPython) {
        Write-Host "Headless install: removing Hotfix Studio from the tool environment."
        uv pip uninstall --python $ToolPython hotfix-studio
    }
    $markerHome = $env:HOTFIX_HOME
    if (-not $markerHome) {
        $profileHome = $env:USERPROFILE
        if (-not $profileHome) { $profileHome = $env:HOME }
        $markerHome = Join-Path $profileHome ".hotfix"
    }
    New-Item -ItemType Directory -Force -Path $markerHome | Out-Null
    New-Item -ItemType File -Force -Path (Join-Path $markerHome "no-studio") | Out-Null
    Write-Host "Hotfix Studio will stay uninstalled across 'hotfix update'."
}
uv tool update-shell | Out-Null
Refresh-SessionPath

$HotfixExe = Join-Path $env:USERPROFILE ".local\bin\hotfix.exe"
Write-Host ""
if (Test-Path $HotfixExe) {
    Write-Host "Hotfix Coder is installed: $HotfixExe" -ForegroundColor Green
} else {
    Write-Host "Hotfix Coder installation finished." -ForegroundColor Green
}
if ($WithoutStudio) {
    Write-Host "Next step: open Windows Terminal and run 'hotfix' to connect OpenRouter or a local model server."
} else {
    Write-Host "Next step: run 'hotfix' for the terminal, or 'hotfix studio' for the browser IDE."
}
