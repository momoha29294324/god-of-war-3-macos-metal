# God of War III Remastered on Apple Silicon

[Português brasileiro](README.pt-BR.md) · [Español](README.es.md)

**Forked from [xPXavierx/gow3-macos-arm64](https://github.com/xPXavierx/gow3-macos-arm64).**
This fork develops **Play**, a native ARM64 port for iPhone, iPad and Mac.
Play compiles the game’s CPU code ahead of time and translates PS4 graphics
commands directly to Metal 4. The Mac test app shares the renderer with iOS
so developers can reproduce scenes and compare results across devices.

This is an experimental source repository. Bring your own compatible game
dump. Full campaign compatibility remains unverified.

## Choose a target

| Target | Game version and graphics | Start here |
| --- | --- | --- |
| iPhone and iPad · Play | CUSA01740 v01.00 · Metal 4 | [Device setup and controls](packaging/ios/PLAY.md#run-on-a-registered-device) |
| Apple Silicon Mac · Play | CUSA01740 v01.00 · Metal 4 | [Mac test builds and first-battle replay](docs/ios-metal4-migration.md#mac-本地测试包与复测) (Chinese) |
| Apple Silicon Mac · desktop launcher | CUSA01623 v1.02 or a matching CUSA01740 dump · Vulkan via MoltenVK | [Launcher setup and supported dumps](packaging/macos/launcher/COMMUNITY.md) |

The [upstream releases](https://github.com/xPXavierx/gow3-macos-arm64/releases)
provide the original Mac desktop app. For this fork’s Metal 4 changes, build
from `main` using the instructions below.

## Run Play on iPhone or iPad

1. Use a device running iOS or iPadOS 26 or later with Metal 4 and BC texture
   support. [Sign the Play IPA](packaging/ios/PLAY.md#sign-locally) for your
   device and install it.
2. Copy your game image and the **matching graphics image** to local storage.
   Keep both files outside the IPA. Play accepts full, compact and opening
   DMROMFS1 game images.
3. Select both files in Play. If the graphics package fails verification,
   use the `shaders-<fingerprint>.img` produced with that IPA. Play checks
   the complete hashes even when two packages share the same six-character
   filename suffix.

For CUSA01740, press **○** to confirm the brightness, New Game and difficulty
prompts. Press **×** to skip the opening.

## Build and contribute

Clone this repository using **Code** on GitHub. From the checkout root, run

```sh
git switch main
git submodule update --init --recursive
```

**Play** requires an Apple Silicon Mac running macOS 26 or later, full Xcode
with the Metal toolchain, ARM64 Python 3.12, CMake, Ninja and SPIRV-Cross.
The [local build guide](packaging/ios/PLAY.md#build-locally) lists the pinned
TouchNX revision, upstream compiler tools, [launcher artwork](docs/ios-launcher-preview/README.md)
and local game and shader inputs. Use `--play` for gameplay builds. Add
`--host` to both build commands to include the Mac test target.

For an unsigned iPhone and iPad build, see the [IPA-only GitHub Actions guide](packaging/ios/PLAY.md#github-actions-for-ipa-builds).

**Desktop launcher** builds use a separate toolchain. Follow the
[ARM64 compiler guide](packaging/macos/aot/README.md), [runtime and renderer
build](packaging/macos/native/README.md#dependencies-and-builds) and
[app packaging instructions](packaging/macos/launcher/COMMUNITY.md#packaging-from-source-maintainers-only).

For graphics issues, check [shader coverage](packaging/ios/SHADER_COVERAGE.md)
and the [performance measurements on main](docs/main-fps-ledger.md) (Chinese).
When reporting a problem, include the target, commit, device, OS, game revision
and steps to reproduce. Remove personal paths and device identifiers from logs.
Keep game files, saves, generated game code and memory captures private.

## Credits and license

- [Felipe Prado’s gow3_pc](https://github.com/FelipePrado0/gow3_pc), [bbport](https://github.com/deadinside28/bloodborne_pc) and [shadPS4](https://github.com/shadps4-emu/shadPS4) — port and runtime foundations.
- [GOW3rehooked](https://github.com/cuesta4/GOW3rehooked) and [OlympusPort](https://github.com/KaueSantosOFC/OlympusPort) — shader tools and game-specific optimizations.
- [nxnative](https://github.com/seedds/nxnative) and [ps4-native-mac](https://github.com/manjarqo/ps4-native-mac) — Metal command recording and GCN translation.
- [Daedalus](https://github.com/erickmendes22/gow3_android_daedalus_fork) — effect controls and buffer copy optimizations.

Thanks to Supermedo, cuesta4, bloodborne-native, Khronos/MoltenVK and the runtime,
codec and shader library authors. [Full credits and revisions](docs/CREDITS.md).

[GPL-2.0-or-later](LICENSE). Third-party components retain their own licenses.
This project is not affiliated with Sony Interactive Entertainment or Santa Monica
Studio. No game assets, dump, saves or prepared game code are distributed.
