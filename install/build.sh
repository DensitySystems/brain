#!/bin/sh
# Build the archive people install. The version comes from brain_cli/__init__.py.
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
mkdir -p "$root/dist"
python3 -B "$root/install/build.py" -o "$root/dist/brain"
echo "$root/dist/brain"
