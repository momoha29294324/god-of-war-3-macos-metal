#!/bin/zsh
# SPDX-License-Identifier: GPL-2.0-or-later
# Inside the app: prepares the save folder, then becomes the game.
R="${0:A:h}/../Resources"; U="$HOME/Library/Application Support/God of War III Metal"
fail() { osascript -e "display alert \"God of War III\" message \"$1\"" >/dev/null 2>&1; exit 1; }
source "$R/settings.sh"; GAME="$(<"$R/game-folder")"
pgrep -x play-test >/dev/null && fail "The game is already running."
[ -r "$GAME/eboot.bin" ] || fail "Game folder missing, or macOS refused access to it: $GAME"
mkdir -p "$U/User" "$U/tmp" && cd "$U" || fail "Could not create the save folder."
[ -f log.txt ] && mv -f log.txt log-previous.txt
# One copy of the saves per launch, the last ten are kept.
if [ -d User/savedata ]; then
  mkdir -p backups; cp -cR User/savedata "backups/$(date +%Y%m%d-%H%M%S)"
  ls -d backups/20*(N) | sort -r | tail -n +11 | while read old; do rm -rf "./$old"; done
fi
export G3_GAME_DIR="$GAME" GOW3_GPU_USER_DIR="$U/User" TMPDIR="$U/tmp/"
# One report per session: pictures (touchpad click or F9), usage, summary, crash. The last 20 are kept, and any with pictures.
export G3_REPORT_DIR="$U/reports/$(date +%Y%m%d-%H%M%S)"; mkdir -p "$G3_REPORT_DIR"
ls -d reports/20*(N) | sort -r | tail -n +21 | while read old; do [ -z "$(ls "$old"/capture-*.png(N) 2>/dev/null)" ] && rm -rf "./$old"; done
/usr/bin/nice -n 10 /usr/bin/python3 "$R/watch.py" $$ "$G3_REPORT_DIR" "$U/log.txt" >/dev/null 2>&1 </dev/null &!
/usr/bin/caffeinate -d -i -w $$ & # a controller does not keep the display awake
exec "${0:A:h}/play-test" "$R/rom.img" "$R/shaders.img" "$R/Game/Pair.plist" "$R/Game" "$U/User" > log.txt 2>&1 </dev/null
