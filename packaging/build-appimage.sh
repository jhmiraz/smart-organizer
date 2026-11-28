#!/bin/sh
# Build dist/Smart_Organizer-x86_64.AppImage. Needs: pip install . pyinstaller, and wget.
set -e
cd "$(dirname "$0")/.."
pyinstaller --noconfirm --onedir --name organizer packaging/entry.py
rm -rf build/AppDir && mkdir -p build/AppDir/usr/bin
cp -r dist/organizer/. build/AppDir/usr/bin/
cp packaging/AppRun build/AppDir/AppRun && chmod +x build/AppDir/AppRun
cp packaging/smart-organizer.desktop build/AppDir/
cp packaging/icon.png build/AppDir/smart-organizer.png
TOOL=build/appimagetool-x86_64.AppImage
[ -x "$TOOL" ] || { wget -q -O "$TOOL" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; chmod +x "$TOOL"; }
ARCH=x86_64 "$TOOL" --appimage-extract-and-run build/AppDir dist/Smart_Organizer-x86_64.AppImage
