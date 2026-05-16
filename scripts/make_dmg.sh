#!/usr/bin/env bash
# Packages dist/TypeFlow.app into dist/TypeFlow-<version>.dmg.
# Run scripts/build_release.sh first to produce the .app.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

APP="dist/TypeFlow.app"
if [ ! -d "$APP" ]; then
  echo "$APP not found. Run ./scripts/build_release.sh first."
  exit 1
fi

VERSION=$(/usr/bin/plutil -extract CFBundleShortVersionString raw "$APP/Contents/Info.plist" 2>/dev/null || echo "0.1.0")
DMG="dist/TypeFlow-${VERSION}.dmg"
STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT

# Stage the .app + a symlink to /Applications so users can drag-to-install.
cp -R "$APP" "$STAGING/"
/bin/ln -s /Applications "$STAGING/Applications"

rm -f "$DMG"

# Create a compressed, read-only DMG sized just larger than its contents.
/usr/bin/hdiutil create \
  -volname "TypeFlow" \
  -srcfolder "$STAGING" \
  -ov \
  -format UDZO \
  -fs HFS+ \
  "$DMG" > /dev/null

# Ad-hoc sign the DMG itself (cosmetic — doesn't help with Gatekeeper but
# makes `codesign -dv` happy on the file).
/usr/bin/codesign --force --sign - "$DMG" 2>/dev/null || true

echo
echo "Built: $DMG"
echo "Size:  $(du -sh "$DMG" | awk '{print $1}')"
echo "SHA256: $(/usr/bin/shasum -a 256 "$DMG" | awk '{print $1}')"
echo
echo "Distribution notes:"
echo "  - Upload this .dmg to your GitHub release."
echo "  - First-time users must right-click the .app → Open to bypass Gatekeeper."
echo "    See README.md for the full instructions to include in your release notes."
