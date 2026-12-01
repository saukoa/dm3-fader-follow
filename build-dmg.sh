#!/bin/bash
set -e

PYTHON=/opt/homebrew/bin/python3.11
APP_NAME="DM3 Fader Follow"
DMG_NAME="DM3-Fader-Follow"
BUILD_DIR="$(pwd)/build-dmg-tmp"

echo "→ Building .app..."
cd "$(dirname "$0")"
$PYTHON setup.py py2app 2>&1 | grep -v "^running\|zip_safe\|Skipping"

APP_PATH="dist/${APP_NAME}.app"
if [ ! -d "$APP_PATH" ]; then
    echo "ERROR: $APP_PATH not found after build"
    exit 1
fi

echo "→ Creating .dmg..."
rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR"
cp -r "$APP_PATH" "$BUILD_DIR/"
cp com.local.dm3-fader-follow.plist "$BUILD_DIR/"

# Simple install instructions inside the dmg
cat > "$BUILD_DIR/Install.txt" <<'EOF'
DM3 Fader Follow — Install

1. Drag "DM3 Fader Follow.app" to /Applications

2. Copy the LaunchAgent so it auto-starts at login:
     cp /Volumes/DM3\ Fader\ Follow/com.local.dm3-fader-follow.plist \
        ~/Library/LaunchAgents/
     launchctl load ~/Library/LaunchAgents/com.local.dm3-fader-follow.plist

3. Edit the LaunchAgent plist if you installed the app somewhere other than /Applications.

The app stores its config in ~/.dm3-follow.json (created on first run).
EOF

hdiutil create \
    -volname "$APP_NAME" \
    -srcfolder "$BUILD_DIR" \
    -ov \
    -format UDZO \
    "dist/${DMG_NAME}.dmg"

rm -rf "$BUILD_DIR"
echo "→ Done: dist/${DMG_NAME}.dmg"
