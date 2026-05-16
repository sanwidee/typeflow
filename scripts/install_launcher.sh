#!/bin/bash
# Internal: writes the .app's MacOS executable. Called by build_app.sh.
set -euo pipefail
TARGET="$1"
PYTHON_BIN="$2"
APP_PY="$3"

cat > "$TARGET" <<EOF
#!/bin/bash
exec "$PYTHON_BIN" "$APP_PY" >> "\$HOME/.typeflow.log" 2>&1
EOF
chmod +x "$TARGET"
