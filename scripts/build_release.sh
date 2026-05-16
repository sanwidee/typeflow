#!/usr/bin/env bash
# Builds a self-contained "TypeFlow.app" via PyInstaller — no system
# Python required by the end user. Output: dist/TypeFlow.app
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

if [ ! -d .venv ]; then
  echo "venv not found. Run ./run.sh once first to install dependencies."
  exit 1
fi

# Ensure PyInstaller is available in the build venv.
./.venv/bin/pip install --quiet --upgrade pyinstaller

# Refresh the icon if the SVG is newer.
if [ ! -f assets/icon.icns ] || [ assets/icon.svg -nt assets/icon.icns ]; then
  ./scripts/build_icon.sh
fi

# Clean previous build artifacts.
rm -rf build dist

# Run PyInstaller.
./.venv/bin/pyinstaller --noconfirm typeflow.spec

APP="dist/TypeFlow.app"
if [ ! -d "$APP" ]; then
  echo "Build failed: $APP not found"
  exit 1
fi

# Strip the quarantine xattr so the app launches cleanly on this machine.
/usr/bin/xattr -cr "$APP" || true

# Ad-hoc sign the bundle. Required for AMFI to allow loading the bundled
# .so files when the .app is opened via Finder (vs. terminal launch).
/usr/bin/codesign --force --deep --sign - "$APP"

echo
echo "Built: $APP"
echo "Size:  $(du -sh "$APP" | awk '{print $1}')"
echo
echo "Next:  ./scripts/make_dmg.sh    (to package as a .dmg)"
