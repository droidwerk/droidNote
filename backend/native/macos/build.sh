#!/bin/sh
# Gera o droidnote-audiotap universal. Uso: build.sh [pasta de saída]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/build"}
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for arch in x86_64 arm64; do
  swiftc -O -target "$arch-apple-macos14.2" "$here/audiotap.swift" -o "$tmp/$arch" \
    -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$here/Info.plist"
done
lipo -create "$tmp/x86_64" "$tmp/arm64" -output "$out/droidnote-audiotap"
codesign --force --sign - --identifier app.droidnote.audiotap "$out/droidnote-audiotap"
echo "$out/droidnote-audiotap"
