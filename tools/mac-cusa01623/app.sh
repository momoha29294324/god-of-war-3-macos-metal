#!/bin/zsh
# SPDX-License-Identifier: GPL-2.0-or-later
# app.sh: packs "God of War III.app" into $GOW3_BUILD. Do not share the result, it contains code made from your game.
set -e; H="${0:A:h}"; B="${GOW3_BUILD:-$HOME/GOW3-Build}"; O="$B/out"; A="$B/God of War III.app"
for f in play-test rom.img shaders.img Game/Pair.plist; do [ -e "$O/$f" ] || { echo "missing $O/$f: run prepare.py and build.py"; exit 1; }; done
pgrep -x play-test >/dev/null && { echo "close the game first"; exit 1; }
N="$B/.new.app"; rm -rf "$N"; mkdir -p "$N/Contents/MacOS" "$N/Contents/Resources"; R="$N/Contents/Resources"
cp "$H/launch.sh" "$N/Contents/MacOS/launch"; chmod +x "$N/Contents/MacOS/launch"; cp -c "$O/play-test" "$N/Contents/MacOS/"
cp "$H/settings.sh" "$H/watch.py" "$R/"; cp -c "$O/rom.img" "$O/shaders.img" "$R/"; cp -cR "$O/Game" "$R/Game"; readlink "$B/GOW3/GOW3" > "$R/game-folder"
cat > "$N/Contents/Info.plist" <<'P'
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>CFBundleExecutable</key><string>launch</string><key>CFBundleIdentifier</key><string>local.gow3.metal4.game</string>
<key>CFBundleName</key><string>God of War III</string><key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string><key>CFBundleVersion</key><string>1</string>
<key>LSRequiresNativeExecution</key><true/><key>LSMinimumSystemVersion</key><string>26.0</string><key>NSHighResolutionCapable</key><true/>
<key>LSApplicationCategoryType</key><string>public.app-category.productivity</string><key>LSSupportsGameMode</key><false/><key>GCSupportsGameMode</key><false/>
<key>NSDownloadsFolderUsageDescription</key><string>To read your game files.</string></dict></plist>
P
codesign -f -s - "$N/Contents/MacOS/play-test"; codesign -f -s - "$N"; codesign --verify --deep --strict "$N"
rm -rf "$A"; mv "$N" "$A"; echo "$A"
