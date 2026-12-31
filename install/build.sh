#!/bin/sh
# Build the Linux and Windows install packages for Density Brain CLI.
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
version=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$root/brain")
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

for name in linux windows; do
    pack="$stage/brain-$version"
    mkdir -p "$pack/install"
    cp "$root/README.md" "$root/LICENSE" "$root/brain" "$pack/"
    if [ "$name" = "linux" ]; then
        cp "$root/install/install.sh" "$pack/install/install.sh"
        chmod 755 "$pack/install/install.sh" "$pack/brain"
        out="$root/dist/brain-$version-linux.tar.gz"
        mkdir -p "$root/dist"
        tar -C "$stage" -czf "$out" "brain-$version"
    else
        cp "$root/install/install.ps1" "$pack/install/install.ps1"
        chmod 755 "$pack/brain"
        out="$root/dist/brain-$version-windows.zip"
        mkdir -p "$root/dist"
        rm -f "$out"
        ( cd "$stage" && zip -qr "$out" "brain-$version" )
    fi
    rm -rf "$pack"
    echo "$out"
done
