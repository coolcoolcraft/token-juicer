#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MACOS_DIR="$ROOT_DIR/macos"
APP_OUT="$ROOT_DIR/dist/TokenJuicer.app"
ZIP_OUT="$ROOT_DIR/dist/TokenJuicer-macos.zip"
INSTALL_APP="/Applications/TokenJuicer.app"

DO_INSTALL=false
DO_OPEN=false
DO_ZIP=false
HELPER_BIN=""

while [ $# -gt 0 ]; do
  case "$1" in
    --install) DO_INSTALL=true; shift ;;
    --open) DO_OPEN=true; shift ;;
    --zip) DO_ZIP=true; shift ;;
    --helper)
      HELPER_BIN="${2:-}"
      shift 2
      ;;
    *)
      echo "Unknown flag: $1 (supported: --install, --open, --zip, --helper <path>)" >&2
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
APP_VERSION="$(python3 -c "import re, pathlib; m = re.search(r'^version\s*=\s*\"([^\"]+)\"', pathlib.Path('$ROOT_DIR/pyproject.toml').read_text(encoding='utf-8'), re.M); print(m.group(1) if m else '0.1.0')" 2>/dev/null || echo '0.1.0')"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $APP_VERSION" "$APP_OUT/Contents/Info.plist" >/dev/null 2>&1 || true
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $APP_VERSION" "$APP_OUT/Contents/Info.plist" >/dev/null 2>&1 || true
if [ -f "$MACOS_DIR/AppIcon.icns" ]; then
  cp "$MACOS_DIR/AppIcon.icns" "$APP_OUT/Contents/Resources/AppIcon.icns"
fi

# Embed standalone juicer helper binary if provided or built in dist/juicer
if [ -z "$HELPER_BIN" ] && [ -x "$ROOT_DIR/dist/juicer" ]; then
  HELPER_BIN="$ROOT_DIR/dist/juicer"
fi
if [ -n "$HELPER_BIN" ] && [ -f "$HELPER_BIN" ]; then
  mkdir -p "$APP_OUT/Contents/Helpers"
  cp "$HELPER_BIN" "$APP_OUT/Contents/Helpers/juicer"
  chmod +x "$APP_OUT/Contents/Helpers/juicer"
  echo "📦 Embedded standalone helper: Contents/Helpers/juicer"
fi

SIGN_ID="${TJ_CODESIGN_IDENTITY:-}"
if [ -z "$SIGN_ID" ]; then
  if security find-identity -p codesigning 2>/dev/null | grep -q '"TokenJuicer Local Signer"'; then
    SIGN_ID="TokenJuicer Local Signer"
  else
    SIGN_ID="-"
  fi
fi

echo "🔏 Signing v$APP_VERSION with identity: $SIGN_ID"
if [ -f "$APP_OUT/Contents/Helpers/juicer" ]; then
  codesign --force --sign "$SIGN_ID" "$APP_OUT/Contents/Helpers/juicer" >/dev/null 2>&1 || true
fi
codesign --force --deep --sign "$SIGN_ID" "$APP_OUT" >/dev/null 2>&1

echo "✅ Built: $APP_OUT"

if [ "$DO_ZIP" = true ]; then
  rm -f "$ZIP_OUT"
  ditto -c -k --sequesterRsrc --keepParent "$APP_OUT" "$ZIP_OUT"
  echo "🗜️ Packaged: $ZIP_OUT"
fi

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
