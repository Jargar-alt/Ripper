#!/usr/bin/env bash
# Build Release Ripper.app with xcodebuild and ad-hoc codesign (deep).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DERIVED="${ROOT}/build/DerivedData"
CONFIG="${CONFIGURATION:-Release}"

if [[ ! -d "$ROOT/Vendor/runtime/bin" ]]; then
  echo "Vendor/runtime missing — run scripts/fetch-runtime.sh first" >&2
  exit 1
fi

rm -rf "$DERIVED"
xcodebuild \
  -project "$ROOT/Ripper.xcodeproj" \
  -scheme Ripper \
  -configuration "$CONFIG" \
  -derivedDataPath "$DERIVED" \
  -destination 'platform=macOS,arch=arm64' \
  CODE_SIGN_IDENTITY="-" \
  CODE_SIGNING_ALLOWED=YES \
  CODE_SIGNING_REQUIRED=NO \
  DEVELOPMENT_TEAM= \
  build

APP="$DERIVED/Build/Products/$CONFIG/Ripper.app"
if [[ ! -d "$APP" ]]; then
  echo "error: expected app at $APP" >&2
  exit 1
fi

# Ensure runtime + scripts are inside the bundle (build phase should already copy them).
mkdir -p "$APP/Contents/Resources/Scripts" "$APP/Contents/Resources/runtime"
cp -f "$ROOT/Scripts/albumdl.py" "$ROOT/Scripts/albumq.py" "$APP/Contents/Resources/Scripts/"
rsync -a --delete "$ROOT/Vendor/runtime/" "$APP/Contents/Resources/runtime/"

ENTITLEMENTS="$ROOT/Ripper/Ripper.entitlements"
echo "==> ad-hoc codesign --deep"
codesign --force --deep --options runtime --entitlements "$ENTITLEMENTS" --sign - "$APP"
codesign --verify --deep --strict --verbose=2 "$APP" || true
echo "APP_PATH=$APP"
echo "$APP" > "$ROOT/build/APP_PATH.txt"
