#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"
NAME="ContextHelper"
VERSION="$("$PYTHON" -c 'from contexthelper.version import VERSION; print(VERSION)')"
ARCH="$(uname -m)"
DMG="dist/$NAME-$VERSION-$ARCH.dmg"
STAGING="build/dmg"

echo "== PyInstaller $VERSION ($ARCH)"
"$PYTHON" -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyinstaller packaging/ContextHelper.spec

echo "== self-test of dist/$NAME.app"
"dist/$NAME.app/Contents/MacOS/$NAME" --self-test | tee build/self-test.txt
grep -qF "self-test ok $VERSION" build/self-test.txt

echo "== $DMG"
rm -rf "$STAGING" "$DMG"
mkdir -p "$STAGING"
ditto "dist/$NAME.app" "$STAGING/$NAME.app"
ln -s /Applications "$STAGING/Applications"
for attempt in 1 2 3; do
    hdiutil create -volname "$NAME $VERSION" -srcfolder "$STAGING" -fs HFS+ -format UDZO -ov "$DMG" && break
    if [ "$attempt" = 3 ]; then
        exit 1
    fi
    sleep 10
done
ls -l "$DMG"
