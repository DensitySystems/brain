#!/bin/sh
# Install Density Brain CLI 0.1.0 for the current user.
set -eu

version=0.1.0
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
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        python=$(command -v "$candidate")
        break
    fi
done
if [ -z "$python" ]; then
    echo "Python 3.11 or newer is required." >&2
    exit 1
fi
if ! "$python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "Python 3.11 or newer is required." >&2
    exit 1
fi

prefix=${PREFIX:-"$HOME/.local"}
lib="$prefix/lib/brain"
bindir="$prefix/bin"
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

echo "Installed Density Brain CLI $version"
echo "Command: $bindir/brain"
case ":$PATH:" in
    *":$bindir:"*) ;;
    *) echo "Add $bindir to PATH, then open a new terminal." ;;
esac
echo "Sign-in: https://densitysystems.tech"
echo "Hub:     https://mcp.densitylabs.tech/mcp"
