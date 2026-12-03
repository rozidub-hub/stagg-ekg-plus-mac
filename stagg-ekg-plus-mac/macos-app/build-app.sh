#!/bin/bash
# Builds the release zip (the proven Terminal launcher) and, separately, the
# experimental standalone .app. Usage: ./macos-app/build-app.sh  (from the repo root)
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/dist"
rm -rf "$OUT" && mkdir -p "$OUT/StaggKettle"
cp "$ROOT"/src/stagg_kettle.py "$ROOT"/src/diagnose.py "$ROOT"/src/*.command "$OUT/StaggKettle/"
chmod +x "$OUT"/StaggKettle/*.command
(cd "$OUT" && zip -qry "Stagg-Kettle-mac.zip" StaggKettle)

APP="$OUT/Stagg Kettle.app/Contents"
mkdir -p "$APP/MacOS" "$APP/Resources"
cp "$ROOT/macos-app/Info.plist" "$APP/Info.plist"
cp "$ROOT/macos-app/launcher.sh" "$APP/MacOS/stagg-kettle"
cp "$ROOT/src/stagg_kettle.py" "$APP/Resources/"
chmod +x "$APP/MacOS/stagg-kettle"
if command -v codesign >/dev/null; then codesign --force --deep -s - "$OUT/Stagg Kettle.app"; fi
echo "Built $OUT/Stagg-Kettle-mac.zip (release) and $OUT/Stagg Kettle.app (experimental)"
