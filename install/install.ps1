# Install Density Brain CLI for the current user.
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"

$Dest = Join-Path $env:LOCALAPPDATA "Brain"
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) { $UserPath = "" }
$Parts = @($UserPath -split ";" | Where-Object { $_ -and ($_ -ne $Dest) })
if ($Uninstall) {
    foreach ($name in @("brain", "brain.cmd")) {
        Remove-Item (Join-Path $Dest $name) -Force -ErrorAction SilentlyContinue
    }
    [Environment]::SetEnvironmentVariable("Path", ($Parts -join ";"), "User")
    Write-Output "Removed. Threads and the sign-in are still in ~\.config\brain."
    exit 0
}

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = $Here
if (-not (Test-Path (Join-Path $Src "brain"))) {
    $Src = Split-Path -Parent $Here
}
if (-not (Test-Path (Join-Path $Src "brain"))) {
    Write-Error "The brain program was not found next to this installer."
}

function Find-Python {
    foreach ($name in @("py", "python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        if ($name -eq "py") {
            & $cmd.Source -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
            if ($LASTEXITCODE -eq 0) { return @{ Exe = $cmd.Source; Prefix = @("-3") } }
        } else {
            & $cmd.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
            if ($LASTEXITCODE -eq 0) { return @{ Exe = $cmd.Source; Prefix = @() } }
        }
    }
    return $null
}

$Python = Find-Python
if (-not $Python) {
    Write-Error "Python 3.11 or newer is required."
}

& $Python.Exe @($Python.Prefix) -m pip install --user --disable-pip-version-check windows-curses
if ($LASTEXITCODE -ne 0) {
    Write-Warning "The window library could not be installed. brain ask and the other commands work; the screen does not."
}

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
Copy-Item (Join-Path $Src "brain") (Join-Path $Dest "brain") -Force

$PyExe = $Python.Exe
$PyArgs = ($Python.Prefix -join " ")
$Cmd = @"
@echo off
"$PyExe" $PyArgs "%~dp0brain" %*
"@
Set-Content -Path (Join-Path $Dest "brain.cmd") -Value $Cmd -Encoding ascii

$NewPath = (@($Dest) + $Parts) -join ";"
[Environment]::SetEnvironmentVariable("Path", $NewPath, "User")

$Version = & $PyExe @($Python.Prefix) (Join-Path $Dest "brain") --version
Write-Output "Installed $Version"
Write-Output "Command: $(Join-Path $Dest 'brain.cmd')"
Write-Output "Open a new terminal, then run brain."
Write-Output "Sign-in: https://densitysystems.tech"
Write-Output "Hub:     https://mcp.densitylabs.tech/mcp"
