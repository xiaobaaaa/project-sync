#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
test "$(uname -s)" = Darwin || { echo 'Build on macOS with Xcode Command Line Tools.' >&2; exit 1; }
umask 077
mkdir -p build
target='build/Project Sync.app'
test ! -e "$target" || { echo 'Move the previous build aside first.' >&2; exit 1; }
stage=$(mktemp -d "$PWD/build/.build.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
bundle="$stage/Project Sync.app"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
cp app/Info.plist "$bundle/Contents/"
cp app/{agent,engine,routing,worker}.py "$bundle/Contents/Resources/"
/usr/bin/plutil -lint "$bundle/Contents/Info.plist"
/usr/bin/clang -fobjc-arc -Os -framework Cocoa app/menu.m -o "$bundle/Contents/MacOS/ProjectSync"
/usr/bin/codesign --force --sign - "$bundle"
/usr/bin/codesign --verify --deep --strict "$bundle"
mv -n "$bundle" "$target"
printf 'Built %s\n' "$target"
