# Hotfix Coder zero-prerequisite installer for Windows (PowerShell 5.1+ and 7+).
# Usage: irm https://hotfixcoder.com/install.ps1 | iex
$ErrorActionPreference = "Stop"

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
uv tool update-shell | Out-Null
Refresh-SessionPath

$HotfixExe = Join-Path $env:USERPROFILE ".local\bin\hotfix.exe"
Write-Host ""
if (Test-Path $HotfixExe) {
    Write-Host "Hotfix Coder is installed: $HotfixExe" -ForegroundColor Green
} else {
    Write-Host "Hotfix Coder installation finished." -ForegroundColor Green
}
Write-Host "Next step: open Windows Terminal and run 'hotfix' to connect OpenRouter or a local model server."
