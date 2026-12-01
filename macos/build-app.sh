#!/bin/bash
set -euo pipefail

project="$(cd "$(dirname "$0")/.." && pwd -P)"
output="${1:-$project/dist/Second Brain.app}"

if [[ "$output" != /* || "$output" != *.app || -e "$output" || -L "$output" ]]; then
  printf '%s\n' '指定一个尚不存在的绝对 .app 路径。' >&2
  exit 1
fi

mkdir -p "$(dirname "$output")"
staging="$(mktemp -d "$(dirname "$output")/.secondbrain-app.XXXXXX")"
trap 'rm -rf "$staging"' EXIT
bundle="$staging/Second Brain.app"
mkdir -p "$bundle/Contents/MacOS" "$staging/module-cache"
plist="$bundle/Contents/Info.plist"
cat > "$plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>local.secondbrain.menubar</string>
  <key>CFBundleExecutable</key><string>SecondBrain</string>
  <key>CFBundleName</key><string>Second Brain</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
/usr/bin/plutil -insert SecondBrainProject -string "$project" "$plist"
/usr/bin/xcrun swiftc -module-cache-path "$staging/module-cache" -O \
  "$project/macos/SecondBrain.swift" -o "$bundle/Contents/MacOS/SecondBrain"
/usr/bin/codesign --sign - "$bundle"
/usr/bin/codesign --verify --strict "$bundle"
mv "$bundle" "$output"
printf '%s\n' "$output"
