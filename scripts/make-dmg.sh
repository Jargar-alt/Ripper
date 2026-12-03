#!/usr/bin/env bash
# Build a drag-to-Applications DMG from a signed Ripper.app
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="${1:-}"
OUT="${2:-$ROOT/dist/Ripper.dmg}"

if [[ -z "$APP" || ! -d "$APP" ]]; then
  echo "usage: $0 /path/to/Ripper.app [out.dmg]" >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT")"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/ripper-dmg.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT

APP_NAME="$(basename "$APP")"
# Hard-link tree when possible to avoid doubling disk use on the runner.
if ! cp -Rc "$APP" "$STAGE/$APP_NAME" 2>/dev/null; then
  cp -R "$APP" "$STAGE/$APP_NAME"
fi
ln -s /Applications "$STAGE/Applications"

cat > "$STAGE/HOW TO OPEN.txt" <<'EOF'
Ripper is not notarized with Apple (unless a paid Developer build says otherwise).

First launch on a new Mac:
1. Drag Ripper into Applications.
2. Right-click Ripper → Open → Open (confirm the Gatekeeper dialog).
   Or: System Settings → Privacy & Security → Open Anyway.
3. Fallback in Terminal:
   xattr -dr com.apple.quarantine /Applications/Ripper.app

No Homebrew, Python, or Xcode required — everything is inside the app.
EOF

VOL="Ripper"
rm -f "$OUT"
# UDZO = zlib-compressed; avoids a full-size UDRW scratch image (which OOMed CI).
hdiutil create -volname "$VOL" -srcfolder "$STAGE" -ov -format UDZO -imagekey zlib-level=9 "$OUT"
echo "Wrote $OUT"
ls -lh "$OUT"
df -h . || true
