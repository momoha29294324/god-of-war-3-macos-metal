# God of War III on Mac: native Apple Silicon port with Metal 4

*God of War III Remastered* (PS4, **CUSA01623**) running natively on macOS: no Rosetta, no Wine, no Vulkan or MoltenVK. The game's x86-64
code is translated to ARM64 ahead of time, and its graphics commands go straight to Metal 4. 60 real frames per second, 60 generated ones,
so 120 on screen.

**No game files here: you need your own copy.** The code and shaders produced from the game are not here either. They are made on your Mac,
from your copy, when you build.

This is a modified version of [**devinhurry/gow3-apple-native**](https://github.com/devinhurry/gow3-apple-native), which did the hard part.
That project targets CUSA01740, and also runs on iPhone and iPad: go there for those. See [Credits](#credits).

> **Status: early, January 2027.** It starts and plays. Only the opening and the first fights have been tested, on one Mac: MacBook Pro
> M5, 24 GB, macOS 27.2. Nobody has finished the game with it yet.

## What this version adds

- **CUSA01623 support** in the Metal 4 engine, reading the game straight from its folder (no 48 GB image to build).
- **1080p rendering at 120 Hz** for this version of the game, upscaled with MetalFX.
- **Our own frame generation**, driven by the game's motion vectors and depth. About 3.5 W less on the GPU than MetalFX frame interpolation
  in our first scripted comparison (10.9 and 11.2 W, against 14.6 W).
- **Far fewer first-run freezes**: 614 pipelines for this version are ready at startup. With an empty cache, frames over 40 ms went from
  65 to 10 (one run each).
- **The effects of the whole game can be prepared ahead** (`packaging/ios/campaign_bank.py`): 14,351 pipelines, made from your own game files.
  On a save that loads a new area, the worst frame went from 2.7 s to none over 40 ms (one run each). Checked against a session it had never
  seen, it had predicted 319 of 326 effects exactly. The step-by-step guide is not written yet: the build below works without it.
- **Rendering fixes**: solid foliage, bloom at high resolution.
- **Less waste**: two full-screen copies removed per pair of frames, Metal resources reused from one frame to the next, lighter memory
  barriers in the translated code.
- **Effects are remembered**: up to 4,096 effects met while playing are kept and ready at the next launch. The original
  limits (512 effects, 8 MB) suit a shorter session.
- **A double-clickable app** that keeps a copy of your saves at every launch.

## Known problems

- **It runs hot.** 46 to 50 W for the whole Mac and about 100 °C on the chip in a busy fight. This is what we are working on.
- Generated frames can show small dots along a blade, faded particles, and doubled tutorial text when the camera moves.
- A short freeze (0.1 to 0.7 s) can still happen the first time an effect appears, mostly in cutscenes and new areas. It is gone the next
  time. With the campaign bank above, about 2% of the effects should still do this.
- The window's own dialogs are in French for now.
- Not tested: most of the game, loading a save after a restart, other Macs, other versions of the game.

## What you need

- An Apple Silicon Mac with macOS 26 or later, and the full Xcode with its Metal toolchain.
- `brew install python@3.12 cmake ninja`
- Your own decrypted copy of CUSA01623, version 01.00. The build checks `eboot.bin` and stops if yours is different.
- The [0.4.22 release of gow3-macos-arm64](https://github.com/xPXavierx/gow3-macos-arm64/releases/tag/v0.4.22). It provides the translator's
  sources. **Play with it first**: its shader cache (`User/cache/CUSA01623`) is what the Metal 4 shaders are converted from. An effect it
  never met is compiled while you play.

## Build

```sh
git clone --recurse-submodules https://github.com/momoha29294324/god-of-war-3-macos-metal
cd god-of-war-3-macos-metal

export GOW3_BUILD="$HOME/GOW3-Build"                       # no spaces in this path
export GOW3_GAME="/path/to/CUSA01623"                      # the folder that contains eboot.bin
export GOW3_RELEASE_APP="/path/to/God of War III.app"      # the 0.4.22 release
export GOW3_SHADER_CACHE="/path/to/User/cache/CUSA01623"   # written by that release

mkdir -p "$GOW3_BUILD/deps"
python3.12 -B packaging/ios/play_deps.py --deps "$GOW3_BUILD/deps" --host --jobs 3
cmake -G Ninja -DCMAKE_BUILD_TYPE=Release -S "$GOW3_BUILD/deps/spirv-cross" -B "$GOW3_BUILD/deps/cross-cli"
cmake --build "$GOW3_BUILD/deps/cross-cli"

python3.12 -B tools/mac-cusa01623/prepare.py
python3.12 -B tools/mac-cusa01623/build.py
tools/mac-cusa01623/app.sh
```

These scripts are cleaned-up copies of the ones used for our own build. The whole sequence has **not been rerun from scratch yet**: if a
step fails, open an issue with its output, without personal paths or game files.

**Do not share the app you build**: it contains code and data made from the game.

## Play

| Key | Effect |
|---|---|
| F9, or a click on the DualSense touchpad | Keep a picture of this moment in the session report |
| Cmd+F | Full screen / window |
| F | Show frames per second |
| Cmd+O | Output and MetalFX settings |
| Cmd+R | Rendering resolution |
| Cmd+Q | Quit |

A controller is recommended (the code supports the DualSense, rumble included). Keyboard: WASD to move, J square, I triangle, K cross, L circle,
Q and E for L1 and R1, U and O for L2 and R2.

Keep the window visible: frame generation stops when it is covered. Saves and the log are in
`~/Library/Application Support/God of War III Metal`, with one report per session in `reports/`: your pictures, memory and CPU use, hitches, and the
crash report if there is one. Settings are in `tools/mac-cusa01623/settings.sh`; run `app.sh` again after a change.

## Credits

- [devinhurry/gow3-apple-native](https://github.com/devinhurry/gow3-apple-native): the Metal 4 engine this repository starts from
  (commit `65a67a0`).
- [xPXavierx/gow3-macos-arm64](https://github.com/xPXavierx/gow3-macos-arm64): the macOS ARM64 port.
- [FelipePrado0/gow3_pc](https://github.com/FelipePrado0/gow3_pc), [bbport](https://github.com/deadinside28/bloodborne_pc),
  [bloodborne-native](https://github.com/bloodborne-native) and [shadPS4](https://github.com/shadps4-emu/shadPS4): port, recompiler and runtime.
- [FelipePrado0/SpartanPort](https://github.com/FelipePrado0/SpartanPort): the campaign capture (`CUSA01623.spm`) that names the effects to prepare.
- [GOW3rehooked](https://github.com/cuesta4/GOW3rehooked), [OlympusPort](https://github.com/KaueSantosOFC/OlympusPort) and
  [Daedalus](https://github.com/erickmendes22/gow3_android_daedalus_fork): shader tools and game-specific work.
- [nxnative](https://github.com/seedds/nxnative) and [ps4-native-mac](https://github.com/manjarqo/ps4-native-mac): Metal command recording,
  shader translation and the image format used by `tools/mac-cusa01623/touchnx`.

[Full credits and revisions](docs/CREDITS.md).

## License

[GPL-2.0-or-later](LICENSE), like the projects it is built on. Third-party parts keep their own licenses. The first commit is the original
project, without its promotional artwork and project automation; every change since then is in the history.

Not affiliated with Sony Interactive Entertainment or Santa Monica Studio. God of War is their trademark. No game assets, dump, saves or
prepared game code are distributed here.
