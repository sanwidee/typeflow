#!/usr/bin/env bash
# Renders assets/icon.svg → assets/icon.icns at all macOS icon sizes,
# using macOS's native SVG renderer (qlmanage) + sips.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SVG="${PROJECT_DIR}/assets/icon.svg"
OUT_DIR="${PROJECT_DIR}/assets/icon.iconset"
ICNS="${PROJECT_DIR}/assets/icon.icns"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [ ! -f "$SVG" ]; then
  echo "Missing $SVG"; exit 1
fi

rm -rf "$OUT_DIR" "$ICNS"
mkdir -p "$OUT_DIR"

# Render the SVG at high resolution using macOS Quick Look.
/usr/bin/qlmanage -t -s 1024 -o "$TMP_DIR" "$SVG" > /dev/null
SRC_PNG="$TMP_DIR/$(basename "$SVG").png"
if [ ! -f "$SRC_PNG" ]; then
  echo "qlmanage failed to produce $SRC_PNG"; exit 1
fi

# Generate every size Apple's iconset expects, via sips.
declare -a sizes=(
  "icon_16x16.png:16"
  "icon_16x16@2x.png:32"
  "icon_32x32.png:32"
  "icon_32x32@2x.png:64"
  "icon_128x128.png:128"
  "icon_128x128@2x.png:256"
  "icon_256x256.png:256"
  "icon_256x256@2x.png:512"
  "icon_512x512.png:512"
  "icon_512x512@2x.png:1024"
)
for entry in "${sizes[@]}"; do
  name="${entry%:*}"
  size="${entry##*:}"
  /usr/bin/sips -z "$size" "$size" "$SRC_PNG" --out "$OUT_DIR/$name" > /dev/null
done

/usr/bin/iconutil -c icns "$OUT_DIR" -o "$ICNS"
rm -rf "$OUT_DIR"

echo "Built: $ICNS  ($(du -h "$ICNS" | awk '{print $1}'))"
