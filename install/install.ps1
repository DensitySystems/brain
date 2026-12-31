# Install Density Brain for the current user: one archive and brain.cmd.
param(
    [switch]$Uninstall,
    [switch]$Release
)
$ErrorActionPreference = "Stop"
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}

function Fail([string]$Message) {
    [Console]::Error.WriteLine($Message)
    exit 1
}

if (-not $env:LOCALAPPDATA) {
    Fail "The install folder is not set. Nothing was changed."
}

$DestDir = Join-Path $env:LOCALAPPDATA "Brain"
$Archive = Join-Path $DestDir "brain"
$CmdPath = Join-Path $DestDir "brain.cmd"

if ($Uninstall) {
    foreach ($name in @("brain", "brain.cmd", "brain.previous", "brain.new", "brain.exe")) {
        $path = Join-Path $DestDir $name
        if (Test-Path $path) { Remove-Item $path -Force -ErrorAction SilentlyContinue }
    }
    if (Test-Path $DestDir) {
        $left = @(Get-ChildItem -Force $DestDir -ErrorAction SilentlyContinue)
        if ($left.Count -eq 0) { Remove-Item $DestDir -Force -ErrorAction SilentlyContinue }
    }
    Write-Output "Removed. Threads and the sign-in are still in the app home."
    exit 0
}

function Find-Python {
    foreach ($name in @("py", "python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        if ($name -eq "py") {
            & $cmd.Source -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
            if ($LASTEXITCODE -eq 0) { return @{ Exe = $cmd.Source; Args = @("-3") } }
        } else {
            & $cmd.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
            if ($LASTEXITCODE -eq 0) { return @{ Exe = $cmd.Source; Args = @() } }
        }
    }
    return $null
}

$Python = Find-Python
if (-not $Python) {
    Fail "Python 3.11 or newer is required."
}

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $Here
$Build = Join-Path $Root "install\build.py"
$Local = (Test-Path (Join-Path $Root "brain")) -and (Test-Path (Join-Path $Root "brain_cli")) -and (Test-Path $Build)

if ($Local -and -not $Release) {
    & $Python.Exe @($Python.Args) -B $Build -o $Archive
    if ($LASTEXITCODE -ne 0) {
        Fail "The archive could not be built. Nothing was changed."
    }
} else {
    $Url = $env:BRAIN_RELEASE_URL
    if (-not $Url) { $Url = "https://api.github.com/repos/DensitySystems/brain/releases/latest" }
    $py = @'
import hashlib, json, os, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path
release_url, dest = sys.argv[1], Path(sys.argv[2])
OFFLINE = "Could not reach the release. Check your connection. Nothing was changed."
BAD_SUM = "The download's checksum does not match. Nothing was changed."
CUT_SHORT = "The download stopped early. Nothing was changed."
MAX_BYTES = 20 * 1024 * 1024

def fail(text):
    sys.stderr.write(text + "\n")
    raise SystemExit(1)

def allowed(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and (parsed.hostname or "") in {"127.0.0.1", "localhost", "::1"}

class Guard(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            fail("The release moved to a place this will not follow. Nothing was changed.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def get(url):
    if not allowed(url):
        fail("The release address is not one this will use. Nothing was changed.")
    request = urllib.request.Request(url, headers={"User-Agent": "Density-Brain-CLI"})
    try:
        with urllib.request.build_opener(Guard).open(request, timeout=30) as response:
            promised = response.headers.get("Content-Length")
            need = int(promised) if promised and str(promised).isdigit() else None
            chunks, total = [], 0
            while True:
                block = response.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_BYTES:
                    fail("The download is too large. Nothing was changed.")
                chunks.append(block)
            data = b"".join(chunks)
            if need is not None and len(data) != need:
                fail(CUT_SHORT)
            return data
    except urllib.error.HTTPError:
        fail(OFFLINE)
    except urllib.error.URLError:
        fail(OFFLINE)
    except TimeoutError:
        fail(OFFLINE)

try:
    index = json.loads(get(release_url).decode("utf-8"))
except json.JSONDecodeError:
    fail("The release index was not readable. Nothing was changed.")
assets = {}
for item in index.get("assets") or []:
    if isinstance(item, dict) and item.get("name") and item.get("browser_download_url"):
        assets[item["name"]] = item["browser_download_url"]
if "brain" not in assets or "SHA256SUMS" not in assets:
    fail("The release has no archive. Nothing was changed.")
blob = get(assets["brain"])
expect = ""
for line in get(assets["SHA256SUMS"]).decode("utf-8", "replace").splitlines():
    parts = line.split()
    if len(parts) >= 2 and parts[-1].lstrip("*") == "brain" and len(parts[0]) == 64:
        expect = parts[0].lower()
        break
if not expect:
    fail("The release has no checksum. Nothing was changed.")
if hashlib.sha256(blob).hexdigest() != expect:
    fail(BAD_SUM)
dest.parent.mkdir(parents=True, exist_ok=True)
tmp = dest.with_name(dest.name + ".new")
tmp.write_bytes(blob)
os.chmod(tmp, 0o755)
os.replace(tmp, dest)
'@
    $runner = Join-Path ([System.IO.Path]::GetTempPath()) ("brain-fetch-" + [guid]::NewGuid().ToString() + ".py")
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllText($runner, $py, $utf8)
    & $Python.Exe @($Python.Args) -B $runner $Url $Archive
    $code = $LASTEXITCODE
    Remove-Item $runner -Force -ErrorAction SilentlyContinue
    if ($code -ne 0) { exit $code }
}

$arg = ""
if ($Python.Args.Count -gt 0) { $arg = ($Python.Args -join " ") + " " }
$cmdText = "@echo off`r`n`"$($Python.Exe)`" ${arg}`"%~dp0brain`" %*`r`n"
[System.IO.File]::WriteAllText($CmdPath, $cmdText, [System.Text.Encoding]::ASCII)

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $UserPath) { $UserPath = "" }
$Parts = @($UserPath -split ";" | Where-Object { $_ -and ($_ -ne $DestDir) })
$NewPath = (@($DestDir) + $Parts) -join ";"
try {
    [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
} catch {
    Write-Output "Add $DestDir to PATH, then open a new terminal."
}

$Version = & $Python.Exe @($Python.Args) $Archive --version
Write-Output "Installed $Version"
Write-Output "Command: $CmdPath"
Write-Output "Open a new terminal, then run brain."
Write-Output "Sign-in: https://densitysystems.tech"
Write-Output "Hub: https://mcp.densitylabs.tech/mcp"
