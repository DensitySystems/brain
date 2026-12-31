#!/bin/sh
# Install Density Brain CLI for the current user.
set -eu

prefix=${PREFIX:-"$HOME/.local"}
lib="$prefix/lib/brain"
bindir="$prefix/bin"
if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$bindir/brain" "$lib/brain"
    rmdir "$lib" 2>/dev/null || true
    echo "Removed. Threads and the sign-in are still in ~/.config/brain."
    exit 0
fi

here=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
if [ -f "$here/brain" ]; then
    src=$here
elif [ -f "$here/../brain" ]; then
    src=$(CDPATH= cd -- "$here/.." && pwd)
else
    echo "The brain program was not found next to this installer." >&2
    exit 1
fi

python=""
for candidate in python3 python python3.14 python3.13 python3.12 python3.11; do
    if command -v "$candidate" >/dev/null 2>&1 &&
        "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
        python=$(command -v "$candidate")
        break
    fi
done
if [ -z "$python" ]; then
    echo "Python 3.11 or newer is required." >&2
    exit 1
fi

mkdir -p "$lib" "$bindir"
cp "$src/brain" "$lib/brain"
chmod 755 "$lib/brain"
quote() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}
cat > "$bindir/brain" << EOF
#!/bin/sh
exec $(quote "$python") $(quote "$lib/brain") "\$@"
EOF
chmod 755 "$bindir/brain"

echo "Installed $("$bindir/brain" --version)"
echo "Command: $bindir/brain"
case ":$PATH:" in
    *":$bindir:"*) ;;
    *) echo "Add $bindir to PATH, then open a new terminal." ;;
esac
echo "Sign-in: https://densitysystems.tech"
echo "Hub:     https://mcp.densitylabs.tech/mcp"
