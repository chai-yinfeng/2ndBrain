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
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources" "$staging/module-cache"
icon="$staging/SecondBrain.icon"
icon_plist="$staging/icon-info.plist"
mkdir -p "$icon/Assets"
cp "$project/macos/assets/icon.json" "$icon/icon.json"
/usr/bin/sips -z 1024 1024 "$project/macos/assets/SecondBrain.png" \
  --out "$icon/Assets/NeuralGalaxy.png" >/dev/null
/usr/bin/xcrun actool --compile "$bundle/Contents/Resources" \
  --platform macosx --target-device mac --minimum-deployment-target 13.0 \
  --app-icon SecondBrain --output-partial-info-plist "$icon_plist" "$icon"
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
for key in CFBundleIconName CFBundleIconFile; do
  value="$(/usr/bin/plutil -extract "$key" raw -o - "$icon_plist")"
  /usr/bin/plutil -insert "$key" -string "$value" "$plist"
done
/usr/bin/plutil -insert SecondBrainProject -string "$project" "$plist"
/usr/bin/xcrun swiftc -module-cache-path "$staging/module-cache" -O \
  "$project/macos/SecondBrain.swift" -o "$bundle/Contents/MacOS/SecondBrain"
/usr/bin/codesign --sign - "$bundle"
/usr/bin/codesign --verify --strict "$bundle"
mv "$bundle" "$output"
printf '%s\n' "$output"
