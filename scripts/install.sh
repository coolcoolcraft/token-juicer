#!/usr/bin/env bash
set -euo pipefail

# TokenJuicer macOS One-Line Installer (zero Python/uv/Xcode prerequisites)
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.sh | bash
# Optional env overrides:
#   TOKEN_JUICER_REPO="owner/token-juicer" (for forks)
#   TOKEN_JUICER_VERSION="latest" (or "v0.2.0")

REPO="${TOKEN_JUICER_REPO:-coolcoolcraft/token-juicer}"
VERSION="${TOKEN_JUICER_VERSION:-latest}"
APP_DEST="/Applications/TokenJuicer.app"
BIN_DIR="$HOME/.local/bin"

if [ "$VERSION" = "latest" ]; then
  DOWNLOAD_URL="https://github.com/${REPO}/releases/latest/download/TokenJuicer-macos.zip"
  SUMS_URL="https://github.com/${REPO}/releases/latest/download/SHA256SUMS.txt"
else
  DOWNLOAD_URL="https://github.com/${REPO}/releases/download/${VERSION}/TokenJuicer-macos.zip"
  SUMS_URL="https://github.com/${REPO}/releases/download/${VERSION}/SHA256SUMS.txt"
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "🍹 Downloading TokenJuicer (${VERSION}) for macOS..."
curl -fL --progress-bar "$DOWNLOAD_URL" -o "$TMP_DIR/TokenJuicer-macos.zip"

# Best-effort SHA256 verification against official SHA256SUMS.txt
if command -v shasum >/dev/null 2>&1 && curl -fsSL "$SUMS_URL" -o "$TMP_DIR/SHA256SUMS.txt" 2>/dev/null; then
  EXPECTED_SHA="$(awk '$2 ~ /TokenJuicer-macos\.zip$/ {print tolower($1); exit}' "$TMP_DIR/SHA256SUMS.txt")"
  if [ -n "$EXPECTED_SHA" ]; then
    ACTUAL_SHA="$(shasum -a 256 "$TMP_DIR/TokenJuicer-macos.zip" | awk '{print tolower($1)}')"
    if [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
      echo "❌ SHA256 mismatch! Expected $EXPECTED_SHA, got $ACTUAL_SHA" >&2
      exit 1
    fi
    echo "🔐 SHA256 verified."
  fi
fi

echo "📦 Extracting TokenJuicer.app..."
ditto -x -k "$TMP_DIR/TokenJuicer-macos.zip" "$TMP_DIR/extracted"

pkill -x TokenJuicerBar >/dev/null 2>&1 || true
pkill -f "Contents/Helpers/juicer web" >/dev/null 2>&1 || true
sleep 0.4

rm -rf "$APP_DEST"
mv "$TMP_DIR/extracted/TokenJuicer.app" "$APP_DEST"

# Ensure no quarantine attribute or App Translocation blocks first launch / helper CLI
xattr -dr com.apple.quarantine "$APP_DEST" >/dev/null 2>&1 || true

# Expose bundled standalone `juicer` CLI to ~/.local/bin
if [ -x "$APP_DEST/Contents/Helpers/juicer" ]; then
  mkdir -p "$BIN_DIR"
  ln -sf "$APP_DEST/Contents/Helpers/juicer" "$BIN_DIR/juicer"
  echo "🔗 Linked CLI: $BIN_DIR/juicer"
  "$APP_DEST/Contents/Helpers/juicer" sidecar-install >/dev/null 2>&1 || true
fi

open "$APP_DEST"
echo "✅ TokenJuicer installed and launched!"
echo "   Tip: Ensure $BIN_DIR is in your PATH to use the 'juicer' CLI anywhere."
echo "   If you use Antigravity, enable 'TokenJuicer 续跑桥' once in Antigravity Automations."
