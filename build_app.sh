#!/usr/bin/env bash
# Builds "TypeFlow.app" — a double-clickable .app whose executable is a
# shell script that exec's the Python app directly. Re-run this if you move
# the project directory.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="TypeFlow"
INSTALL_DIR="${HOME}/Applications"
APP_BUNDLE="${INSTALL_DIR}/${APP_NAME}.app"
PYTHON_BIN="${PROJECT_DIR}/.venv/bin/python"
APP_PY="${PROJECT_DIR}/app.py"

if [ ! -x "$PYTHON_BIN" ]; then
  echo "venv not found at $PYTHON_BIN. Run ./run.sh once first to install dependencies."
  exit 1
fi

mkdir -p "$INSTALL_DIR"
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS"
mkdir -p "$APP_BUNDLE/Contents/Resources"

# Build (or refresh) the .icns from the SVG.
if [ ! -f "$PROJECT_DIR/assets/icon.icns" ] || \
   [ "$PROJECT_DIR/assets/icon.svg" -nt "$PROJECT_DIR/assets/icon.icns" ]; then
  bash "$PROJECT_DIR/scripts/build_icon.sh"
fi
cp "$PROJECT_DIR/assets/icon.icns" "$APP_BUNDLE/Contents/Resources/typeflow.icns"

# Delegate writing the launcher to a helper so this script's own argv
# doesn't end up containing the pattern (which would poison process matches).
bash "$PROJECT_DIR/scripts/install_launcher.sh" \
  "$APP_BUNDLE/Contents/MacOS/typeflow" \
  "$PYTHON_BIN" \
  "$APP_PY"

cat > "$APP_BUNDLE/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>TypeFlow</string>
    <key>CFBundleDisplayName</key><string>TypeFlow</string>
    <key>CFBundleIdentifier</key><string>com.weedlabs.typeflow</string>
    <key>CFBundleExecutable</key><string>typeflow</string>
    <key>CFBundleIconFile</key><string>typeflow</string>
    <key>CFBundleVersion</key><string>0.1.0</string>
    <key>CFBundleShortVersionString</key><string>0.1.0</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSMicrophoneUsageDescription</key>
    <string>TypeFlow records audio to transcribe it locally.</string>
</dict>
</plist>
EOF

# Force LaunchServices to pick up the (re)built bundle.
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "Built: $APP_BUNDLE"
echo
echo "Next:"
echo "  1. Cmd+Shift+G → ~/Applications → double-click 'TypeFlow'"
echo "     (or drag to /Applications)"
echo "  2. Grant Microphone + Accessibility + Input Monitoring when prompted"
echo "  3. Optional: System Settings → General → Login Items → add 'TypeFlow'"
echo "  4. Logs: ~/.typeflow.log"
