#!/bin/sh
# Install Density Brain for the current user: one file, no environment.
set -eu

release_url=${BRAIN_RELEASE_URL:-https://api.github.com/repos/DensitySystems/brain/releases/latest}
prefix=${PREFIX:-"$HOME/.local"}
bindir="$prefix/bin"
dest="$bindir/brain"

say() {
    printf '%s\n' "$1"
}

die() {
    printf '%s\n' "$1" >&2
    exit 1
}

find_python() {
    for candidate in python3 python python3.14 python3.13 python3.12 python3.11; do
        if command -v "$candidate" >/dev/null 2>&1; then
            if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
                command -v "$candidate"
                return 0
            fi
        fi
    done
    return 1
}

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$dest" "$dest.previous" "$dest.new" "$dest.cmd"
    rmdir "$bindir" 2>/dev/null || true
    say "Removed. Threads and the sign-in are still in the app home."
    exit 0
fi

force_release=0
if [ "${1:-}" = "--release" ]; then
    force_release=1
fi

python=$(find_python) || die "Python 3.11 or newer is required."

here=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
root=$(CDPATH= cd -- "$here/.." && pwd)
if [ "$force_release" -eq 0 ] && [ -f "$root/brain" ] && [ -d "$root/brain_cli" ] && [ -f "$root/install/build.py" ]; then
    mkdir -p "$bindir"
    "$python" -B "$root/install/build.py" -o "$dest.new"
    chmod 755 "$dest.new"
    mv -f "$dest.new" "$dest"
else
    # Sentences here match brain update. This copy has to stand alone in a release.
    "$python" -B - "$release_url" "$dest" <<'PY'
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

release_url, dest = sys.argv[1], Path(sys.argv[2])
OFFLINE = "Could not reach the release. Check your connection. Nothing was changed."
BAD_SUM = "The download's checksum does not match. Nothing was changed."
CUT_SHORT = "The download stopped early. Nothing was changed."
TOO_BIG = "The download is too large. Nothing was changed."
MAX_BYTES = 20 * 1024 * 1024


def fail(text: str) -> None:
    sys.stderr.write(text + "\n")
    raise SystemExit(1)


def allowed(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return True
    host = parsed.hostname or ""
    return parsed.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}


class Guard(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not allowed(newurl):
            fail("The release moved to a place this will not follow. Nothing was changed.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url: str) -> bytes:
    if not allowed(url):
        fail("The release address is not one this will use. Nothing was changed.")
    request = urllib.request.Request(url, headers={"User-Agent": "Density-Brain-CLI"})
    try:
        with urllib.request.build_opener(Guard).open(request, timeout=30) as response:
            promised = response.headers.get("Content-Length")
            need = int(promised) if promised and str(promised).isdigit() else None
            if need is not None and need > MAX_BYTES:
                fail(TOO_BIG)
            chunks = []
            total = 0
            while True:
                block = response.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_BYTES:
                    fail(TOO_BIG)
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
    raise SystemExit(1)


if not allowed(release_url):
    fail("The release address is not one this will use. Nothing was changed.")
try:
    index = json.loads(get(release_url).decode("utf-8"))
except json.JSONDecodeError:
    fail("The release index was not readable. Nothing was changed.")
assets = {}
for item in index.get("assets") or []:
    if isinstance(item, dict) and item.get("name") and item.get("browser_download_url"):
        assets[item["name"]] = item["browser_download_url"]
archive_url = assets.get("brain")
sums_url = assets.get("SHA256SUMS")
if not archive_url or not sums_url:
    fail("The release has no archive. Nothing was changed.")
blob = get(archive_url)
expect = ""
for line in get(sums_url).decode("utf-8", "replace").splitlines():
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
PY
fi

installed=$("$dest" --version) || die "The installed command did not start."
say "Installed $installed"
say "Command: $dest"
case ":$PATH:" in
    *":$bindir:"*) ;;
    *) say "Add $bindir to PATH, then open a new terminal." ;;
esac
say "Sign-in: https://densitysystems.tech"
say "Hub: https://mcp.densitylabs.tech/mcp"
