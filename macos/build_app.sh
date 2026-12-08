#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MACOS_DIR="$ROOT_DIR/macos"
APP_OUT="$ROOT_DIR/dist/TokenJuicer.app"
INSTALL_APP="/Applications/TokenJuicer.app"

DO_INSTALL=false
DO_OPEN=false
for arg in "$@"; do
  case "$arg" in
    --install) DO_INSTALL=true ;;
    --open) DO_OPEN=true ;;
    *)
      echo "Unknown flag: $arg (supported: --install, --open)" >&2
      exit 1
      ;;
  esac
done

rm -rf "$APP_OUT"
mkdir -p "$APP_OUT/Contents/MacOS" "$APP_OUT/Contents/Resources"

echo "🔨 Compiling TokenJuicerBar (Objective-C / AppKit)..."
clang -O2 -fobjc-arc -Wall -Wextra -Wno-unused-parameter \
  -mmacosx-version-min=13.0 \
  -framework Cocoa \
  -lsqlite3 \
  "$MACOS_DIR/Sources/TokenJuicerBar/"*.m \
  -o "$APP_OUT/Contents/MacOS/TokenJuicerBar"

cp "$MACOS_DIR/Info.plist" "$APP_OUT/Contents/Info.plist"
if [ -f "$MACOS_DIR/AppIcon.icns" ]; then
  cp "$MACOS_DIR/AppIcon.icns" "$APP_OUT/Contents/Resources/AppIcon.icns"
fi

SIGN_ID="${TJ_CODESIGN_IDENTITY:-}"
if [ -z "$SIGN_ID" ]; then
  if security find-identity -p codesigning | grep -q '"TokenJuicer Local Signer"'; then
    SIGN_ID="TokenJuicer Local Signer"
  else
    SIGN_ID="-"
  fi
fi

echo "🔏 Signing with identity: $SIGN_ID"
codesign --force --deep --sign "$SIGN_ID" "$APP_OUT" >/dev/null 2>&1

echo "✅ Built: $APP_OUT"

TARGET_APP="$APP_OUT"
if [ "$DO_INSTALL" = true ]; then
  rm -rf "$INSTALL_APP"
  cp -R "$APP_OUT" "$INSTALL_APP"
  codesign --force --deep --sign "$SIGN_ID" "$INSTALL_APP" >/dev/null 2>&1
  TARGET_APP="$INSTALL_APP"
  echo "📦 Installed: $INSTALL_APP"
fi

if [ "$DO_OPEN" = true ]; then
  pkill -x TokenJuicerBar >/dev/null 2>&1 || true
  sleep 0.3
  open "$TARGET_APP"
  echo "🚀 Launched: $TARGET_APP"
fi
