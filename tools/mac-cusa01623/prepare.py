#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Once per build folder: link the dump, prepare the tools and translate the game's code."""
import config

game = config.need("GOW3_GAME", "your CUSA01623 folder, the one that contains eboot.bin")
app = config.need("GOW3_RELEASE_APP", "God of War III.app from the 0.4.22 release")
config.setup()
import aot
from mobile_profile import prepare
from part import toolchain
from tools import resource_files as romfs

link = config.BUILD / "GOW3/GOW3"
link.parent.mkdir(exist_ok=True)
if link.is_symlink():
    link.unlink()
if link.exists():
    raise SystemExit(f"{link} exists and is not a link: move it first")
link.symlink_to(game, target_is_directory=True)
aot.configure(config.WORK)
resources = toolchain(config.WORK, app)
print("profile:", prepare(config.BUILD, resources, scan=True))
# The engine checks these four files in an image. The game itself reads the folder.
names = ("EXEC/WAD/PS4_LE/SHELL.WAD", "sce_sys/param.sfo", "sce_sys/pic1.png", "sce_sys/icon0.png")
romfs.pack(config.OUT / "rom.img", {"romfs/" + n: romfs.Span(game / n) for n in names})
print("ready: now run build.py")
