# CUSA01740 on iOS 26

The iPhone app and Mac test run the same statically recompiled ARM64 game.
The graphics path goes from GNM calls through PM4 packets to native
[Metal 4](https://developer.apple.com/documentation/metal/understanding-the-metal-4-core-api)
render and compute encoders. The video decoder supplies image planes to this
path. VideoOut presents the completed game frame. Optional optical-flow frame generation runs after VideoOut and defaults to off.

The renderer reads live registers and guest memory. It resolves shader
variants using the vertex format, binds resources using Metal 4 argument
tables and uses residency sets to keep them alive until GPU completion.
A guest event or CPU readback waits for completion. On a missing or
incompatible indexed draw program the Play renderer can translate the
current GNM vertex or fragment stage and compile it through MTL4Compiler.
The first draw may stall. [Shader coverage](SHADER_COVERAGE.md) describes
which bindings qualify and how to precompile more of them. Unsupported
packets, programs or bindings still stop with a diagnostic. The mobile
build audits the linker inputs, symbols, dependencies and Metal selectors.
There is no Vulkan, MoltenVK or CPU JIT in this profile. The original
desktop application retains its separate renderer.

## Run on a registered device

Use iOS 26 or later with Metal 4 and BC texture support. Install the signed
IPA for your device. Keep the game volume and the matching `shaders.img`
outside the IPA. Tap the game image or graphics package in the bottom row to
select files, or copy both into the app’s Files folder.
When several game volumes are present, select one from the menu. Restart the
app to switch packs. Use local files for random access during play.

Use the numbered graphics image beside the IPA, `shaders-<first six fingerprint characters>.img`.
Play keeps `shaders.img` for build tools. If a different image already uses the
same number, build in a separate output directory. The app identifies files by
content even after a rename. In the Files app, any top-level
`.img` in the game's Documents folder can be discovered by content.
The picker also accepts a valid graphics package with another extension.
An explicitly selected, compatible package takes priority; otherwise a
compatible Documents file is chosen in stable filename order. Earlier packs
can have the same six-digit number: Play still checks the complete expected
image SHA-256 and index plus the library and native payload hashes. Do not
delete old images if you keep previous IPAs.

| Game image | How the app reads it |
| --- | --- |
| Full `romfs.img` | Direct reads from `romfs/` |
| Compact `romfs.img` | On-demand reads through `g3/lzfse.index` |
| Opening `rom-part.img` | Direct or compressed reads, with a separate save folder for packs containing the executable or module directory |

You may rename game images to any unique `.img` filename.
You can repack assets, including a changed region file, without rebuilding
the app. The reader checks the container layout, bounds, readable startup
file and compressed block integrity. It does not compare game data with a
packaging-time fingerprint. The compiled executable and modules always come
from the build. Changing program code requires a new build. Use the matching
Metal library for the selected build.

On CUSA01740, press ○ at brightness, New Game and difficulty. Press × to
skip the opening. Move with the left stick, strike with □ and △. On iPhone
in landscape, start a swipe in empty space on the right half of the screen
to dodge. This includes the screen edges outside the safe area. Moving more
than 4 points gives full tilt. Buttons respond immediately. A finger that
starts on a button can slide off it or onto another button without activating
the right stick. The floating gear keeps its menu and drag
gestures. A short swipe stays active for up to 120 ms from the first tilt.
Reversing, centering the stick or touching down again takes effect immediately.
The left stick starts where your thumb lands. Its base stays put inside
the ring, even at full tilt. Drag past the ring and the base moves just
enough to keep your thumb on its edge. When grabbed, move back and forth
across the center without lifting your thumb. Tap **L3+R3** at
the bottom center to press both stick buttons together. A physical
gamepad button hides the overlay. Touch the screen to show it again.

Open the floating gear → **编辑当前按键布局** and drag **整体不透明度**
to preview the opacity of all buttons and sticks together. **单键不透明度**
adjusts just the selected control. At 0% overall opacity the controls still
respond to touch. Landscape and portrait save separately.

Choose **虚拟按键皮肤** in **设置 → 操控** or **悬浮齿轮 → 操控设置**.
Both orientations use the same skin. The palette in **编辑当前按键布局**
previews the skin until you save or cancel. Changing the artwork preserves
button positions, touch targets and opacity. Classic labels remain the default.
To add a skin, register a unique preference ID, menu name, frame, glyphs and
colors in `PadSkin.h`. Both menus use that catalog. New artwork goes in
`PadArtwork.h` as native paths on a 100-unit grid. Images are cached only
in memory at the current control size and display scale.

In **设置 → 操控**, **游戏震动** turns game rumble on or off and **震动强度**
sets its strength from 0 to 100%. Rumble starts enabled at 100%. Turning it off
preserves the selected strength. Game rumble follows the active gamepad,
even when you use the touch controls.
With no gamepad connected, Play uses the iPhone's built-in haptics. A connected
gamepad without vibration support stays silent. The Mac Play test and devices
without built-in haptics need a compatible gamepad. Changing controllers or
leaving the iPhone app stops the current effect. **触感反馈强度** controls
touch button taps independently. Release the slider to preview the intensity.
The default is 100%. Set it to 0% to silence button taps.

The supplied opening sample contains only the start of the campaign and
parts of the cinematics. Full and compact layouts can be exercised with
repacked opening data. This does not establish full campaign compatibility.

### Game language and subtitles

On first use, Play follows the device's preferred languages in order.
Both Simplified and Traditional Chinese preferences select the game's
Traditional Chinese text and English audio. The game needs the Chinese
language file in the selected volume. Subtitles start enabled. Existing
in-game preferences take priority over these defaults.

For the Chinese demo, place the English BCAS25003 expansion
`rom-opening-extended.img` in `$IN`. The packer checks for the Poseidon
cinematic and later sea horse resources, verifies every original file after
decompression and adds only the Chinese WAD from the full CUSA01740 volume.

```sh
python3.12 -B packaging/ios/air_opening_extend.py --chinese \
  --input "$IN" --source "$BASE/iOS/romfs.img" \
  --out "$IN/rom-opening-extended-zh.img" --touchnx "$TN"
```

For a shorter sample, explicitly replace `--input "$IN"` with
`--base "$IN/rom-part.img"` and choose a different output name.
Distribute just the expanded Chinese volume as `rom-part.img` in the demo folder.
Select the new volume in Play. Automatic language selection and the subtitle default
require a rebuilt app. The same paired graphics image works with either volume.

## Build locally

[Prepare the private launcher artwork](../../docs/ios-launcher-preview/README.md)
once per build Mac before packaging Play. The three exported layers work
across builds and game editions, including the short demo.

Use an Apple Silicon Mac with macOS 26+, the full Xcode installation and
Metal toolchain, ARM64 Python 3.12, CMake, Ninja and SPIRV-Cross. The build takes
its compiler sources from the
[0.4.22 ARM64 Mac release](https://github.com/xPXavierx/gow3-macos-arm64/releases/tag/v0.4.22)
and the DMROMFS1 reader and tools from TouchNX revision
`a8f59d4e36ab41aa421d13a3e6d03f93455bfdcf`. Run from the repository root.
Adjust these paths for local inputs. Use a fresh build root outside the
checkout. FFmpeg needs a dependency path without spaces.

To generate a new Play image, supply the base `$IN/shaders.img` and the
matching CUSA01740 compiler caches. The importer resolves bindings,
converts vertex clip space and reuses exact guest functions. It puts the
iPhoneOS supplement and tables into `$OUT/iOS-Play/shaders.img` alongside
the guest and display libraries. Both the Mac replay and iPhone read this
same output. The IPA keeps the small pairing manifest and executable
compiler. Keep the cache and generated files out of Git.

```sh
BASE="$HOME/GOW3-Build"
IN="$BASE/Handoff"
APP="$BASE/God of War III.app"
TN="$HOME/projects/touchnx"
OUT="$BASE/play"
DEPS="$BASE/deps"
export GOW3_IOS_SHADER_CACHE="$BASE/host/User/cache/CUSA01740:$BASE/final-session/User/cache/CUSA01740"

git submodule update --init --recursive
python3.12 -B packaging/ios/play_deps.py --deps "$DEPS" --host --jobs 3
python3.12 -B packaging/ios/part.py --input "$IN" --root "$OUT" \
  --app "$APP" --touchnx "$TN" --play "$DEPS" --jobs 3 --host --frames 1200
GOW3_TEST_PLAY_DEPS="$DEPS" GOW3_TOUCHNX="$TN" python3.12 -B -m unittest discover -s tests -p 'test_ios_*.py'
```

`part.py` selects the first available volume in `$IN` in this order —
`rom-opening-extended-zh.img`, `rom-opening-extended.img`, then `rom-part.img`.
Use `--rom PATH` for an explicit choice. A failed check stops the build.

For an app-only rebuild, add `--shaders "/path/to/shaders.img"` to
`part.py --play` to reuse a combined package from any folder. This takes
precedence over the shader environment variables. With those unset, the
builder uses the combined `$IN/shaders.img` by default. Both paths verify
the image. An existing byte-identical output stays in place.

### Guest resource maps

New base conversions keep descriptor locations in `guest.json`. For a
prebuilt image such as `21c732`, point `GOW3_IOS_BINDING_CACHE` at the
original base directory containing paired `.spv` and v33 `.meta` files.
This is separate from the supplement inputs in `GOW3_IOS_SHADER_CACHE`.
The default for a standard dump is `GOW3-Data/User/cache/CUSA01740`
beside the outer `GOW3` directory. This applies to app-only rebuilds too.

Rebuild the app and its signed `Game/Pair.plist` together. The external
image stays unchanged. Check the build's `Guest bindings` summary. Missing
maps require the GCN resolver and can increase first-use compilation.
Mismatched module hashes, specializations or walker fingerprints stop the
build. See [the resource audit](SHADER_COVERAGE.md#compiler-resource-order).

### Game revisions and repeat builds

`build.py --play-deps ... --profile ...` detects the game revision from
the prepared profile and checks it against the local dump's title ID,
`APP_VER` and full `eboot.bin` digest. Add `--game-version CUSA01740@01.00`
to require that revision explicitly. This is currently the only supported
Play revision. The SFO field `VERSION` and the app's iOS build number
are independent of `APP_VER`.

Register another verified revision in `paired_profiles.game_versions()`
with a unique executable digest, loader manifest and the correct texture
semantics address. Check the preparation recipe, game patches, guest
instruction offsets, static inventory and renderer bindings for that
revision before enabling it. Use a separate output root for each revision.
Each IPA contains one loader and AOT entry. Neither the presets nor a
custom scene size selects a game revision.

Keep `_ios-arm64-build` on local storage across builds. The private
`play-sources` directory holds generated C keyed by boot bytes, function
and offset tables, recompiler, transformation code and environment.
The builder checks every source digest before use. Object reuse separately
checks target flags, compiler, headers, source and object bytes. Keep these
artifacts out of Git. A damaged source cache stops the build. Remove the
reported cache directory and rebuild to regenerate it.

To add candidates from the full game, follow the
[offline precompilation steps](SHADER_COVERAGE.md#precompile-the-linked-wad-programs).
Set `GOW3_IOS_PREBAKE="$OUT/merged/prebake.bin"` and
`GOW3_IOS_SHADER_REQUIREMENTS="$OUT/required.json"` before running `part.py`
without `--shaders`. Supply a combined image or set `GOW3_IOS_SHADER_CACHE`
to build the supplement. The new bank lives in the external image, changes
its fingerprint and requires a matching app build. Reuse the same image
for Mac replay. Keep the old image for previously paired apps.

To inspect the fingerprint or package existing iPhoneOS compiler output
separately, use the following commands.

```sh
python3.12 -B packaging/ios/shader_image.py --touchnx "$TN" \
  --image "$OUT/iOS-Play/shaders.img"
python3.12 -B packaging/ios/shader_image.py --touchnx "$TN" \
  --image "$IN/shaders.img" --native "$OUT/_ios-arm64-build/iphoneos/metal/native.plist" \
  --out "$OUT/repacked/shaders.img"
```

The two build commands accept `--host`. Omit it in both to build for iOS only. Keep
`--play` on the packaging command. The default diagnostic stops after a
textured frame. The extended diagnostic lacks the additional play shaders.
Use the play build for gameplay checks.

The build checks the ARM64 target, game code, IPA layout and Metal libraries.
The optional Mac check mounts the images and uses the same mobile renderer.
Readbacks go to `$OUT/_ios-arm64-build/play-checks/frame-*.png`. The controlled
exit prints `pending=End of bounded run`. Inspect the frames as well as the
exit status. The log separates new game frames from Metal outputs and
generated frames. None of these counters measure an iPhone display.

## GitHub Actions for IPA builds

[Build iOS Play IPA](../../.github/workflows/ios-ipa.yml) runs on a fresh
GitHub-hosted Apple Silicon Mac. It builds the unsigned CUSA01740 Play IPA
and reuses your combined graphics image. Keep that image for installation.
The workflow skips Mac replay, desktop packaging, device signing and releases.

### Prepare the private inputs

Use the same files as a [local Play build](#build-locally). In a private
directory **outside the checkout**, put the playable opening volume under
the name `rom-part.img`, the combined graphics package under `shaders.img`
and the [three exported artwork files](../../docs/ios-launcher-preview/README.md)
in `Launcher/`. A logo-only demo cannot build Play. If your graphics conversion
needs a `<shader_id>.tsv` sidecar, include it next to `shaders.img`. You can
also include the matching [binding cache](#guest-resource-maps) in `bindings/`.

Set `TN` to your TouchNX checkout. Run these commands in Bash in that private directory
to include the pinned source files without Git metadata. Use a fresh directory
with regular files, without symlinks.

```sh
set -euo pipefail
rev=a8f59d4e36ab41aa421d13a3e6d03f93455bfdcf
mkdir touchnx
git -C "$TN" archive "$rev" tools core/resources licenses/nxnative.txt | tar -xf - -C touchnx
files=(rom-part.img shaders.img Launcher/Backdrop.jpg Launcher/Title.png Launcher/Stroke.png touchnx)
for extra in *.tsv bindings; do
  if [[ -e "$extra" ]]; then files+=("$extra"); fi
done
COPYFILE_DISABLE=1 tar -cf inputs.tar "${files[@]}"
shasum -a 256 inputs.tar
```

### Run the workflow

Upload `inputs.tar` to private storage. Under **Settings → Secrets and variables
→ Actions**, set three repository secrets. Use direct HTTPS URLs that do not
redirect. Allow enough time for the queue and the three-hour build timeout.

| Secret | Value |
| --- | --- |
| `GOW3_INPUT_URL` | Signed GET URL for your trusted input archive |
| `GOW3_INPUT_SHA256` | The 64 lowercase hex characters printed by `shasum` |
| `GOW3_IPA_PUT_URL` | Signed PUT URL for one new private object named `GOW3-CUSA01740.ipa` |

Choose **Actions → Build iOS Play IPA → Run workflow** on `main`. The build
verifies the device binary, bundle and paired Metal libraries before uploading
only the IPA. Download it from your storage, compare its SHA-256 with the run
summary and [sign it locally](#sign-locally). Use a new output URL per build
to keep earlier packages. The IPA contains game-derived code, so this workflow
does not post it to public Actions artifacts or store private inputs in a cache.

## Bundle identifiers and test packages

The default iOS play package uses `org.gow3apple.ios` (no `.play`).
To keep a test install separate, add `--bundle-suffix perf` to the build
command above. It produces `org.gow3apple.ios.perf` in
`iOS-Play/GOW3-CUSA01740-Test-perf-Unsigned.ipa`, labelled 战神 III 测试.
Use a single lowercase label, 1–32 ASCII letters/digits with optional internal
hyphens. The reserved `part` label is the default for the standalone opening
diagnostic (the `part.py` command without `--play`), which never shares the
play app's container. A test IPA does not replace files for the official build.
The full/compact shared bundle workflow uses the official ID only.

The old `org.gow3pc.ios.play` app is a different iOS app: a new official build
will not update it in place or automatically inherit its files, saves or
settings. Keep the old app and back up its data before switching.

## Optional guest CPU profile

Both Mac replay and iPhone Play can use the same local Clang IR profile for
the adaptive ARM64 guest translation at `-O3`. This is off by default. It
affects the guest CPU functions only. Keep your existing paired Metal 4
image, quality settings, queries and readback. The first battle does not
exercise every scene, so check other scenes before selecting a release build.

Use the [full game replay inputs](../../docs/metal4-velocity-handoff.md)
and a new experiment directory on the verified build volume. With
`G3_AOT_PROFILE` unset, run the normal `tests/mac_velocity.py build` command
with `--control-only --train-aot`. Run arm A with `--late-combat` in an empty
run directory. This bounded Mac diagnostic writes counters before exit.
The runner merges them using `xcrun llvm-profdata` after a successful run.
Never use training FPS as a performance result or distribute the training
executable. Keep the raw counters, merged profile and receipt outside Git.

For a fresh build, set `G3_AOT_PROFILE` to the **absolute** path of that
run's `guest.profdata`. Keep `guest.profdata.json` next to it. For Mac
replay use `--control-only` and a new work directory. For iPhone use the
same variable during the normal Play build. The profile file is only needed
at build time. A different translation, header set, Clang version or
profile digest requires new training. Check `profile_sha256` in
`aot-O3/aot-policy.json`. Unset the variable and rebuild for the control.
Each SDK keeps separate ordinary, training and profile-guided objects.

## Experimental AOT surface layout cache

Set `G3_AOT_SURFACE_CACHE` **at build time** for iPhone Play or Mac replay.
The default `0` leaves the guest calculation unchanged. Use `verify` to run
the original on every call and stop on any mismatch with a cache hit. Use
`1` to reuse qualified layouts. Rebuild the executable to change modes.
The selected mode appears in the target's `aot-policy.json`.

This experiment is pinned to two generated translation units. A changed
input fails the build. The cache holds layout metadata per thread. It does
not retain texture contents or replace any shader. Only a specific success
path is eligible. Hits reproduce the caller-visible register state and
result fields, leaving the caller's padding alone. They omit temporary
writes below the returned guest stack pointer. Qualification currently
covers Mac first-battle tests. Keep it disabled for releases.

## Optional PM4 worker

Set `G3_PM4_THREAD=1` before launching Play or Mac replay to run PM4
translation and binding on a dedicated pthread. The default serial dispatch
queue and the dedicated worker both feed the existing Metal 4 encoder
thread. Leave `DM_NVN_ENC_THREAD` unset for that path. The PM4 worker reads
its setting when the first submission initializes the ring. Restart to
change modes. Commands stay in submission order and the next frame waits
at the same boundary in both modes.

## Optional GPU completion diagnostics

Ordinary iPhone and Mac builds omit the EOP writer tracker and snapshot
pool. GPU completion, label writes, interrupts, CPU readback and the
interactive presentation ring remain active. To inspect writer ownership
on a diagnostic build, set `G3_EOP_PROBE_BUILD=1` when running `part.py
--play` and its host check. Only such a build reads `G3_EOP_TRACE=1` or
`G3_EOP_SNAPSHOT=1` for this probe. Remove the build flag and rebuild
before release. The Play default uses the shared asynchronous writer.

## Optional vertex lighting experiment

Set `G3_OFFLINE_TUNE=alpha,lighting,offsets,skinning,bounded_lights` when
rebuilding the graphics package and its paired Play build for Mac or iPhone.
The list replaces the offline defaults. It has no effect at runtime.
The [light loop experiment](../../docs/metal-light-bounds.md) checks the
complete range once per loop on selected vertex programs. It stays off by
default because the local improvement did not carry through consistently
to frame completion.

## Audit shaders before signing

Follow [the offline CUSA01740 audit](SHADER_COVERAGE.md) with the original
dump, the paired iPhone shader image and the unsigned IPA. The audit is
mandatory for all Play signing, including test suffixes. Each package
must pass the same checks on the independent inventory, actual library
exports, resource layouts and executable routing. The report lists
descriptor values that can only be checked when a draw or dispatch arrives
under `runtime_checks`. An unsigned diagnostic build may help investigate
failures. Never distribute a diagnostic as a playable release.

## Sign locally

The builder writes `$OUT/iOS-Play/GOW3-CUSA01740.ipa` unsigned. The optional
signer uses an existing local identity and a registered-device profile that
covers the bundle ID in the IPA. An explicit profile for the old ID will be
rejected; an existing valid wildcard profile may already cover the new ID.
Set `PROFILE`, `IDENTITY` (the certificate fingerprint)
and `UDID` to your local values. The signer checks the device and certificate,
reopens the signed archive and verifies its signature and entitlements.
It includes [Increased Memory Limit](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.kernel.increased-memory-limit)
and [Extended Virtual Addressing](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.kernel.extended-virtual-addressing)
independently when the selected profile explicitly authorizes each one.
Device support and available memory still determine actual limits.

```sh
python3.12 -B packaging/ios/sign_play.py --root "$OUT" \
  --shader-requirements "$OUT/required.json" --shaders "$OUT/iOS-Play/shaders.img" --touchnx "$TN" \
  --deps "$DEPS" --profile "$PROFILE" --identity "$IDENTITY" --device "$UDID"
```

The official signed file is `$OUT/iOS-Play/GOW3-CUSA01740-Device.ipa`. For a
test build, pass the same `--bundle-suffix perf` to the signer; it writes
`GOW3-CUSA01740-Test-perf-Device.ipa` and will not replace the official package.

Before publishing an official package that has passed the signer's signature
checks, verify the release metadata locally. This rejects test and legacy IDs
even if someone renames the IPA. It does not upload anything.

```sh
python3.12 -B packaging/ios/sign_play.py --check-release "$OUT/iOS-Play/GOW3-CUSA01740-Device.ipa"
```

Keep the package, game-derived files, save data and provisioning profiles private.

### 启动器

- 首页底部的「游戏镜像」和「着色器」可打开文件选择器。发现多个镜像时，点「选择镜像」切换。着色器不匹配时，点红叉旁的「导入着色器」，选择报错条中指定编号的文件。资源就绪后可点「启动游戏」。
- 「设置」左边显示渲染分辨率、输出档位和原始帧率。动态模式显示渲染上限，自动帧率由游戏控制。运行中的实际渲染尺寸和帧率见性能浮窗。
- 点「设置」可切换「画面显示」「画面特效」「操控」「通用」和「诊断日志」。点箭头切换选项，到两端后停止，或点数值打开列表。各设置页底部的「恢复本页默认」在弹窗确认后只重置当前页。
- 设置右上角的「▶ 开始游戏」使用当前设置启动；游戏中显示「▶ 继续游戏」。在「通用 → 关于」查看设备和系统、六位提交版本、本地时区的构建时间，以及作者南方、QQ 群 1132973525、作者 QQ 313469214 和哔哩哔哩昵称「可不能太乐」。

### 操控

- 在「设置 → 操控」里开关「游戏震动」，拖动「震动强度」滑杆调节强度（0–100%）。默认开启，强度 100%。关闭后保留原来的强度，重启后仍会记住这两项设置。
- 没连手柄时，支持触感反馈的 iPhone 会震动。连接后只让当前手柄震动，手柄不支持震动时手机也保持安静。切换手柄或退到后台会停止当前震动。触屏按键的轻触反馈独立生效。
- 在「设置 → 操控」或「悬浮齿轮 → 操控设置」里拖动「触觉反馈强度」，松手时可试振一次。默认 100%，调到 0% 可关闭虚拟按键的触觉反馈，不影响游戏震动。点本页的「编辑布局」可在启动前或游戏中编辑当前方向的按键，保存或取消后返回操控页。

### 帧率、帧缓冲和补帧

- 「设置 → 画面显示 → 帧缓冲」默认开启，切换后立即生效。参考 nxnative 的快照和显示队列，保留最近两张已完成的原始画面。两帧同时就绪时先显示较早的一张，最多落后一帧。关闭后直接选最新画面。补帧使用自己的队列。
- iPhone 固定 30 FPS 时，显示队列启动时可用一个帧周期建立缓冲，约 33 毫秒。它可以吸收短暂波动，持续渲染低于 30 FPS 时仍会掉帧。自动帧率和 Mac 窗口按需显示，不额外等待。画质、特效、游戏时钟和截图不变。
- iPhone 固定 30 FPS 且关闭补帧时，若 Metal 显示回调从约 16.7 ms 突然变成 33.3 ms，第一次仍按原刷新周期计算下次显示机会，连续两次才采纳较长的周期。这样偶尔错过一次刷新后，可以在 50 ms 后接回 33.3 ms 的节奏。诊断行 `present-driver-targets` 的 `bridged` 统计这一判断触发的次数，不能据此推算实际上屏了多少帧。

- 在「设置 → 画面显示」或游戏中的「快捷菜单 → 帧率」调整原始帧率，当前游戏立即生效并记住设置。默认 **30 FPS**，选择「自动」可沿用游戏节奏；固定上限有 **24、30、40、48、60、80、120 FPS**。过场和固定步长场景仍受游戏自身限制。
- 选择 24、30、40、48 或 60 FPS 后可以打开「补帧」。切换到自动、80 或 120 FPS 会关闭补帧。实际帧率取决于屏幕刷新率、游戏负载和系统限制。
- 补帧会增加显示延迟。低于 60 FPS 时按时间成对提交，60 FPS 时用显示回调安排中间帧。每两张连续原始画面最多生成一张中间帧，遇到停顿会重建历史。原始帧率已接近显示目标时不插帧。比如 120 Hz 屏幕上的 48 FPS 档最多送出 96 张不同时间点的画面。
- 未启用时域超分时，补帧按 nxnative 的画面尺寸上限缩放输入，短边小于 1080 时最多用 720p 的像素量，达到 1080 时最多用 1080p 的像素量。使用时域超分时，补帧保留重建尺寸。混合模式的空间超分同时作用于原帧和中间帧。游戏纹理、读回和截图仍取原始画面。

### 画面比例、输出分辨率和 MetalFX

- 在「设置 → 画面显示」或游戏内「悬浮齿轮 → 分辨率」里选「画面比例」。**铺满**（默认）使用整个横屏，**16:9** 和 **4:3** 会等比居中，空余区域留黑。竖屏时画面在按键上方。切换比例不移动虚拟按键。
- 游戏中切换比例时，相机视野、游戏界面和显示区域一起调整，无需重启，也不会裁切画面。以 16:9 为基准，宽屏向左右扩展，4:3 向上下扩展。固定档位和动态分辨率跟随当前比例。
- 「渲染分辨率」默认 **540p**，动态分辨率和补帧默认关闭。「输出分辨率」默认 **1080p**，还可选 360p、432p、540p、720p、900p 或原生。原生匹配当前显示区域的像素尺寸，其他档位按高度和画面比例计算。游戏中立即生效，iPhone 会记住选择。
- 内部渲染决定场景细节。游戏先把场景写到固定的 VideoOut，低分辨率场景的最终颜色用双线性采样缩放。常见的宽屏手机上 VideoOut 高 720 像素。调整输出只改变最后的显示尺寸，低于屏幕分辨率时系统会把画面铺满显示区域。游戏读回、截图、触控和动态分辨率不变。
- 在「画面显示」或快捷菜单的「分辨率」中，**MetalFX 超分**默认空间超分，还可选关闭、时域超分和混合超分。设备不支持的模式会置灰；空间超分不可用的设备使用关闭。
- 空间超分沿用原有显示流程，放大最终画面。时域超分直接使用当前渲染尺寸的原帧、场景深度和相邻画面估算的运动矢量，先重建再补帧。没有三维场景的菜单和影片使用平面深度。切换渲染尺寸、投影或遇到断帧时重建历史。
- 混合超分按输出宽度除以当前渲染宽度计算倍率。放大不超过 2 倍时仅用时域超分，超过 2 倍时先用时域超分放大到 2 倍，再用空间超分放大到目标。比如 960×540 到 1920×1080 只用时域，640×360 到 1920×1080 先用时域到 1280×720，再用空间到 1920×1080。动态分辨率变化时按实际尺寸重算。
- Mac Play 窗口共用 540p 渲染、1080p 输出和空间超分默认值，按 **⌘O** 选择相同的输出档位和 MetalFX 超分模式。本次窗口内生效。调整窗口大小后，相机跟随窗口比例。无窗口回放没有显示 drawable，默认直接读取 VideoOut，切换比例后的截图通过 Metal 显示通道输出当前比例。

### 抗锯齿和画面特效

- 在「设置 → 画面特效」里选择 **1×**（默认，关闭多重采样）或 **2× MSAA**。1× 可以减轻 GPU 负担，轮廓锯齿会更明显。切换后首次遇到多采样纹理时可能需要编译对应的着色器，无需更换着色器包。
- **镜头抖动**可选关闭、25%、50%、75% 或 100%（默认）。调低后，游戏额外叠加的镜头震动会减弱。正常运镜、独立的镜头摆动和预录动画保持原样。Mac Play 可将 `G3_CAMERA_SHAKE_PERCENT` 设为 `0`、`25`、`50`、`75` 或 `100`。
- **降低纹理**默认开启。宽高都至少为 512 像素、带多级纹理的二维 BC 材质，在确认着色器只用归一化坐标采样时，从第二级开始上传。这样能减少内存占用，近看可能稍模糊。需要原始像素坐标或查询纹理尺寸时使用完整纹理。关闭后恢复原始精度。此选项独立于渲染分辨率、MSAA 和大内存权限。
- 动态阴影和环境光遮蔽默认开启；动态模糊、景深、泛光和软粒子默认关闭。iPhone 和 Mac Play 共用这些默认值。「恢复本页默认」确认后恢复这组设置。关闭泛光时保留主菜单、暂停和升级界面的合成效果。关闭软粒子时仍会绘制粒子，粒子和物体相交处的边缘会更明显。
- iPhone 会记住选择，下一次点「启动游戏」时生效。日志中的 `G3 Play quality` 记录本次采样数和各项开关。

### 暗部增强和调色

iPhone 在「设置 → 画面特效」的开关下方选择，立即生效。点击「恢复本页默认」可重置。Mac Play 在游戏窗口按 **⌘O**，选好后点「应用」，本次游戏内生效。Mac 也能用以下环境变量设置启动值。

| 选项 | 默认值 | 调整范围 | Mac Play 启动变量 |
| --- | --- | --- | --- |
| 暗部增强 | 低 | 关闭、低、中、高 | `G3_SHADOW_BOOST` 取 0、1、2、3 |
| Gamma | 100% | 70%–130%，每档 5%，调高时中间色调变亮 | `G3_GAMMA_PERCENT` |
| 对比度 | 100% | 70%–130%，每档 5% | `G3_CONTRAST_PERCENT` |
| 饱和度 | 100% | 0%–150%，每档 10%，0% 为灰度 | `G3_SATURATION_PERCENT` |

百分比变量填整数，不带百分号。**关闭暗部增强，其他三项设为 100%** 即恢复游戏原有亮度和调色。启动日志的 `G3 Play color` 一行记录四项初值。

暗部增强按像素最亮的颜色通道决定增益，等比例提亮三个通道。它保留纯黑，在最亮通道达到 80% 时不再提亮。调色在游戏自身曝光、调色和亮度设置之后进行，作用于整个游戏画面（包括游戏内菜单和过场）。不改变游戏的曝光回读。普通输出和 MetalFX 时域输入各自对原画面执行一次相同的变换，空间超分直接使用已调色的图像。着色器随应用编译，此功能不要求重制已有的配套图形包。

### 游戏内快捷菜单和按键编辑

- 点悬浮齿轮打开快捷菜单。拖动齿轮可调整位置，重启后保留。未接手柄时，点「虚拟手柄」直接切换显示。接入手柄后，在「操控方式」里选择手柄或虚拟手柄。隐藏齿轮后，三指双击屏幕可重新显示。
- 虚拟按键默认使用斯巴达铜盾皮肤，操控设置页不显示皮肤选项。在布局编辑器的调色盘里可选经典键位、白线圆键、斯巴达铜盾、墨迹彩标。横竖屏共用皮肤，换肤保留原来的布局、触控范围和不透明度。
- 在「编辑当前按键布局」面板底部点调色盘可预览皮肤。点「保存」同时保存皮肤和布局，点「取消」恢复编辑前的样式和布局。
- 「设置 → 画面显示」和快捷菜单的「性能浮窗」均有关闭、FPS（默认）和性能三档。FPS 参考 TouchNX，只显示实际上屏的帧率数字，性能模式在屏幕安全区域顶部用一行显示温度、慢帧比例、分辨率、CPU、GPU、内存和补帧耗时。「Metal 性能信息」可单独开关。
- 「明暗」可即时调整暗部增强、Gamma、对比度和饱和度，选择后自动保存。「完整设置 → 画面特效」中，抗锯齿、镜头抖动和七个开关归入「重启生效」，四项明暗设置归入「立即生效」。
- 在「分辨率」里切换画面比例、选择渲染分辨率、开关动态分辨率，或调整输出分辨率和 MetalFX 超分模式。「帧率」里可以即时调整原始帧率和开关补帧。开启补帧或更换档位后，会先显示原帧，等帧间隔稳定后再插入中间帧。
- 点「完整设置」进入启动器设置页，点「返回游戏」继续当前游戏。齿轮不透明度默认 40%，在「操控」页调整。
- 选「编辑当前按键布局」，直接拖动按键，或从面板顶部的列表选键。金色实线标出按键大小，虚线标出触控范围。点眼睛隐藏或显示所选按键，隐藏的键仍可从列表找回。面板可拖动或收起。
- 除摇杆外，所有圆形游戏按键共用半径 26 点（直径 52 点）的基准，再乘以单键大小和屏幕布局比例。方向键、肩键、选项和 L3/R3 与 ×○□△ 使用相同基准，单键仍可分别缩放。
- 横屏默认采用 2026-12-28 手机保存的按键位置、大小、触控范围和不透明度，整体不透明度 37%，左摇杆单独不透明度约 42%。「还原当前布局」恢复这套内置默认；已保存的编辑优先。
- 拖动「整体不透明度」可同时调整所有按键和摇杆，实时预览效果。竖屏整体不透明度仍默认 100%，调到 0% 仍可触控。「单键不透明度」只调整选中的按键或摇杆。
- 原来的「－」触屏键对应 PS4 触摸板，原版用于[拍照模式](https://digitalchumps.com/2015/07/14/gowiiiremastered-rv/)。当前手机版未提供完整触摸板输入，已从触屏及布局编辑器移除；「☰」菜单键保留。
- 横屏和竖屏分别保存。点「还原」可恢复单键或当前方向的默认布局，点「保存」应用修改，点「取消」放弃本次修改。编辑时触屏操作不会发送给游戏，游戏仍在运行，建议先在游戏内暂停。
- iPhone 横屏时，从右半屏空白处或屏幕右侧边缘起滑，超过 4 点就推满右摇杆。按键按下立即响应。从按键滑出会松开该键，滑到其他按键可以换键，整个过程都不会触发右摇杆。悬浮齿轮仍可点击和拖动。
- iPhone 横屏时，左摇杆以手指落点为圆心。手指在外圈内移动时，即使推满，圆心也保持不动。滑出外圈后，圆心只移动超出的距离。被抓住时，拇指左右滑过圆心就能连续换向。
- 横屏左摇杆可以调整静止位置、大小和不透明度，右摇杆没有固定位置。竖屏可分别调整两个摇杆。

### 金手指（iPhone 和 Mac Play）

- iPhone 点悬浮齿轮 →「金手指」，Mac Play 窗口按 **⌘G**。每次启动默认全关，可单独切换或选「全部关闭」。
- 无限生命、无限魔法、无限道具能量、无限怒气在游戏下次更新对应数值时补满。红魂最大值在下次更新红魂时生效。无限二段跳允许在空中再次跳跃，其他动作限制仍然有效。
- 解锁混沌难度只改变游戏查询通关进度时的结果。先开启再进入难度选择，不会写入通关标记。
- **建议另存一份进度。** 关闭开关不会撤销已获得的红魂或已经保存的变化。

### 游戏中切换内部渲染尺寸

- 在「设置 → 画面显示」或悬浮齿轮 →「分辨率」中，分别选择「渲染分辨率」和「动态分辨率」。两项都能在游戏中切换，iPhone 会分别记住。默认固定 720p。
- 渲染分辨率依次为 **360p、432p、540p、720p、1080p、原生**。渲染和输出分辨率均用左箭头调低、右箭头调高，到两端后停止。原生使用游戏画面所在区域的屏幕像素，跟随画面比例和旋转，独立于输出分辨率。固定档位以 16:9 为基准，例如 1080p 档在 16:9 下为 1920 × 1080，在 4:3 下为 1920 × 1440。
- 开启动态分辨率时，所选尺寸是渲染上限。更换档位或选择原生都保留开关状态。关闭后立即固定在所选尺寸。动态模式从 432p 或更低的所选上限起步，按实际新绘制速度和 GPU 耗时逐档调整。低档为 360p、432p、540p，负载允许时可升到 720p、900p、1080p 和更高，最高到所选尺寸。上限低于 360p 时使用该尺寸。
- Mac 和 iPhone 共用以下 60 FPS 基准。选择 80 或 120 FPS 且游戏进入可变步长时，下面所有升降档的毫秒门槛分别乘以 3/4 或 1/2，连续观察的帧数不变。比如 120 FPS 的轻度降档条件是连续两组各 30 帧平均超过 8.75 ms，且每组 GPU 平均超过 7 ms。过场、固定步长、60 FPS 及以下和不限帧回放沿用原门槛。基准改变时重新计数。达到最低档后仍可能掉帧。
- 动态模式独立于 HUD 和性能诊断。重载时每 6 次新绘制检查一次。连续两组平均帧间隔达到 22 ms 且 GPU 累计耗时达到 17 ms/帧就降一档。如果两组都达到 33 ms 和 25 ms/帧，就一次降两档，最低降到 360p 或更低的所选上限。
- 轻度超时时仍按每 30 次新绘制检查，连续两组平均帧间隔超过 17.5 ms 且 GPU 累计耗时超过 14 ms/帧才降一档。连续八组平均帧间隔低于 17 ms 且 GPU 耗时低于 9.5 ms/帧才升一档，重载会清除升档计数。显示上限、输出档位和游戏速度仍由原设置控制。
- 在 Mac Play 窗口按 **⌘R** 可选择渲染档位和开关动态分辨率。Mac 在 540p 及以上额外检查连续两组各 6 次新绘制，若每组平均帧间隔达到 19 ms 且 GPU 耗时达到 14 ms/帧，就提前降一档。
- Mac Play 和无窗口回放可用 `G3_SCENE_SIZE=1080p` 或 `native` 等设置档位，用 `G3_SCENE_DYNAMIC=1` 开启动态分辨率。`G3_SCENE_SIZE=auto60` 使用默认档位并开启动态分辨率。仅无窗口回放可用 `G3_SCENE_SIZE=1099x637` 测试指定像素尺寸。回放的原生尺寸取自 `G3_TEST_VIEWPORT`，默认 1280 × 720。运行中将文本文件原子移入工作目录，使用 `scene-size` 设置档位（无窗口回放也接受像素宽高），`scene-dynamic` 写入 `0` 或 `1` 切换开关，`picture-size` 写入 `宽x高` 改变显示区域。回放读取后会删除文件。
- 尺寸以整像素为单位，每边 1 至 16384，还受设备显存预算限制。切换在帧边界生效，保留颜色、深度和模板内容。全尺寸目标使用输入的宽高，半尺寸目标各自向上取整。阴影、素材和屏幕输出尺寸独立。游戏内 UI 随场景一起绘制，触摸控件和系统菜单使用屏幕坐标。
- 游戏的逻辑 VideoOut 和读回布局在启动时确定。切换比例会更新相机投影，单独更改渲染像素数会保留当前视野。发布包只包含 `Game/` 下的一份启动镜像和一套 AOT，`Pair.plist` 的 `internal_profiles` 使用 schema 2。旧双镜像包需要重新打包。

### 纹理溯源（iPhone 和 Mac Play）

用于排查贴图花屏、错位和纹理绑定失败。默认关闭。请先记下存档和复现场景。

1. 画面已经异常时，打开 iPhone 的悬浮齿轮 → 纹理溯源，或在 Mac Play 按 **⌘T**，直接选「抓取下一帧」保存 JSON。抓取会等待 Metal 完成工作，可能暂停片刻。
2. 要追踪素材来源，请在读档或进入目标区域**之前**选「开始记录」。这一步只记录历史。两分钟内看到异常时，再打开同一菜单选「抓取下一帧」。若纹理槽绑定失败，记录期间会自动保存错误信息。可以选「停止记录」取消。
3. 重新打开菜单查看结果。iPhone 可点「分享上次报告」，或到「文件 → 我的 iPhone → 战神 III」取 `TextureTrace.json`。Mac 菜单会显示本次 User 目录下的完整路径。每次成功导出都会覆盖上一份，失败、取消或超时会保留旧文件。请核对 `timeUTC`。报告只包含描述信息和校验值，不含纹理像素、游戏内存、存档或截图。

| 报告内容 | 如何判断 |
| --- | --- |
| `kind=bindingFailure` | 查看 `failure.stage`、`slot`（从 0 开始）、`format`、`tile`、尺寸和 Metal 类型。`actualMetalType=null` 表示未取得纹理。这类报告不读取尚未完成的 GPU 工作。 |
| `kind=frame` | `compared` 是实际比对的纹理数。为 0 时换一帧重试。先看 `guestMetalDifferences` 和 `wadGuestDifferences`，再在 `textures` 里找对应材质。 |
| `guestVsMetal=false` | 绑定时的游戏内存按独立算法还原后，与 Metal 纹理不同。查看 `firstDifferentBlockXY`（4×4 像素块坐标），检查上传、排列和缓存失效。 |
| `source=wadRange` | `wad` 和 `offset` 是最近一次覆盖排列输入的文件区间。`wadVsGuest=false` 时检查读取后对数据的处理。地址可能复用，差异本身不足以认定文件损坏。 |
| `source=unknown/partial/unmatched` | 缺少完整的读取或排列历史，例如在记录前就已加载。没有来源的纹理不计入 WAD 比对。`lastObservedWrite` 只追踪已接入的 DMA、内存写回和 GPU 读回，不覆盖所有 CPU 指令。 |

仅抓取一帧里首次绑定的共享只读 2D BC1–5、BC7 材质（tile 13，mip 0）。不抓渲染目标和深度。每次最多 256 项、单项 8 MiB、游戏内存快照合计 24 MiB。报告分别统计不支持、超预算和读取失败。全部比对一致时，可继续检查其他纹理、采样器和着色器。

无窗口 Mac 回放在隔离的测试目录中设置 `G3_TEXTURE_TRACE=1` 启动，看到问题时在该进程的工作目录创建空文件 `trace-textures`。回放会消费这个文件，报告写到传入的 User 目录。

### iPhone 性能诊断（默认关闭）
从「设置 → 诊断日志」点选「性能诊断」，再开始游戏。勾选状态会记住，所有信息写入「文件 → 我的 iPhone → 战神 III → log.txt」，无需创建或编辑 `env.txt`。「性能诊断」和「掉音诊断」默认都关闭，启动器里的选择优先于 `env.txt` 或启动环境中的诊断开关。排查结束可取消勾选，下次启动游戏生效。此项不改变分辨率、帧率上限、着色器、存档或游戏输入。

- 在错误弹窗或启动页点「导出日志」，通过系统分享面板分享本次 `log.txt` 的副本或存储到「文件」。分享结束或取消后只删除临时副本。错误弹窗里的「复制错误」仍只复制错误摘要。
- `preplay-performance-diagnostics` 确认本次生效，`GNM worker CPU ... worker wall ...` 分开报告线程 CPU 时间与经过时间。
- `Metal 4 policy` 每 60 次输出记录当前提交槽位上限、长通道拆分阈值、提前提交阈值和编码线程每批命令上限。`Metal 4 uniform snapshots` 每 60 个 GNM 作业记录常量复用开关、命中次数和节省的临时缓冲大小。两组数据的统计区间可能不同。
- `Metal 4 GPU spans` 合并本组收到的游戏队列 GPU 执行区间。每次输出平均覆盖 `covered_ms` 毫秒，区间之间平均空档合计 `gap_ms` 毫秒，其中紧跟查询提交的部分为 `after_query_ms`。整组最长空档为 `max_gap_ms` 毫秒。无有效区间、时间戳异常或区间表溢出时省略这四项。显示队列可以利用这些空档。各类提交按结束原因分组，`query` 可能包含此前的几百次绘制。
- 同一行的 `producer_ms`、`recorder_ms`、`precommit_ms`、`queued_ms` 和 `unknown_ms` 合计为 `gap_ms`，只统计上一段 GPU 工作结束到下一段开始之间的部分。分界点依次为生产者准备提交、编码完成、调用 Metal 提交。提交调用本身计入排队。紧跟游戏输出写入的空档另记为 `after_present_ms`，它也会出现在上述各项中。
- Mac 和 iPhone 的 `Metal 4 producer` 对应同组的 `producer_ms`。从上段 GPU 工作结束开始，按下一批工作所属的 GNM 作业划分。进入提交前为 `before_submit_ms`，检查并等待前一帧边界为 `boundary_ms`，验证和复制命令至入队前为 `snapshot_ms`，入队到工作线程接手为 `dispatch_ms`。线程接手后，末尾等待翻页字的时间记为 `flip_wait_ms`，其余经过时间记为 `pm4_ms`（含调度和其他等待）。缺少作业时间戳或顺序异常的部分记为 `untracked_ms`。这七项加起来约等于 `producer_ms`。
- 同行的三个 `overlap_ms` 只表示时间重叠，不能相加。`pacing_overlap_ms` 是与 VideoOut 拷贝完成后等到刷新目标的实际等待区间重叠的部分，包含唤醒延迟。`prior_flip_overlap_ms` 是与上一作业末尾等待翻页字重叠的部分。`after_present_overlap_ms` 是紧跟游戏输出写入的部分。若三者接近且输出稳定在目标帧率，先对照不限帧结果再判断优化空间。统计每 60 次输出汇总，不输出游戏地址和命令内容。
- 同一行的 `resizes` 和 `merged_resizes` 分别统计本组实际编码的 VideoOut 缩放次数和省下的重复次数。只有同一批命令中源、目标纹理都相同的连续更新才能合并。读回、拍快照、换纹理或提交前先完成缩放。游戏绘制仍使用原场景纹理。
- Mac 和 iPhone 共用同一规则。若一个 GNM 作业等待已提交的遮挡查询至少 4 ms，下一个作业可以在另一个尚未完成的查询后提前提交一批绘制。阈值取上次等待前的绘制数减 224，最低为 224。只用已结束的通道，此后队列忙时不再提前提交。查询写回和完成通知顺序不变。`query_leads` 和 `lead_draws` 分别统计本组提前提交的批次和绘制总数。
- `Metal 4 scanout` 每 60 次 VideoOut 复制报告提交到 GPU 开始的时间、GPU 执行时间、完成到线程唤醒的时间及走独立队列的次数。看 `Metal 4 result waits` 时，注意提交线程等查询结果的时间会与 GPU 绘制重叠。
- 原来合计为 `compute` 的等待和提交现在分成 `transfer`（图像拷贝读回）、`csinputs`（嵌入计算程序读取输入前）和 `csoutputs`（结果写回前）。`Metal 4 transfer` 每 60 次输出报告提前提交次数 `early_segments`、提交后准备目标平铺地址表的次数 `tiled_maps`（含复用）及每次输出均摊的地址准备耗时 `map_ms_per_output`。这部分时间可与 GPU 执行重叠，`result waits` 只计准备后剩余的等待。
- 源和目标各保留一张最近的相对偏移表。只有平铺模式、宽高、行距、位深及矩形位置和尺寸均相同时才复用。两张表和一块像素暂存区各最多常驻 5 MiB，较大的请求仅临时分配。每次仍检查映射、读取最新像素并等待 GPU 完成后写回。
- `Metal 4 transfer stages` 按 60 个任务报告平均拷贝像素数、提交前准备耗时、等待结束后的读取和写回耗时，以及每个任务通过单段可写映射批量写回的次数。32 位平铺拷贝逐块展开地址，保持原有着色器、结果等待和矩形边界。映射跨段或启用写入追踪时沿用分段写回。设备日志的 `Metal 4 sampled textures` 可核对每帧实际重传量。
- 该行的 `native` 和 `unchanged` 是本组累计次数。前者表示以两个可复用的 Metal 共享缓冲区纹理视图执行原拷贝程序，后者表示已核对实际输出和目标内存，无需重复转换和写入。仅对大块、同尺寸和行距、非显示面、模式 10 到 14 的 RGBA8 整数拷贝尝试，每个视图最多 5 MiB。先在映射锁内确认带填充的源图像每个像素相同，再用该值填满输入视图。每次仍执行原着色器并等待完成。逐行检查输出矩形，只有目标映射可写且带填充的整张图仍是同一个值时，才只发布原矩形的写入失效通知。任何像素不同都按原布局写回结果，保留矩形外的内容。
- 默认录制模式下，如果含至少 64 次绘制的图像拷贝提交仍等了至少 4 ms，下个 GNM 作业到达同一提交序号时，可以在已有通道结束处从 32 次绘制开始提前提交一次。仅允许前面至多一批正在执行且录制队列没有待提交批次。普通通道阈值、查询写回、显示和作业结束信号保持原样。
- 性能诊断开启时，`pso-hitch` 也会记录现场着色器在管线创建前超过 2 ms 的阶段。`live-ps-resolve` 包含片元程序匹配、翻译和绑定，`live-ps-library` 包含创建或等待 Metal 库。顶点程序用 `live-vs-` 前缀。
- 同一次启动的按需和预热明细分别保留前 40 和 20 条。常规额度耗尽后，单段耗时超过 1/30 秒的事件还可分别记录 12 和 6 条。`pso-hitch-limit` 带 `reserve=long` 表示长耗时明细也已达到上限。累计计数继续更新。
- `present-actual-intervals` 的 `last_render` 是报告时最近一次已记录的新绘制尺寸（未知时为 0x0），`host_samples` 是客体 2× 表面对应的宿主采样数。窗口内可能发生过切换。
- 看卡顿时读 `present-actual-intervals` 的 `p99_ms`、`max_ms` 和 `low1_fps`。在同一前台会话中，按有效上屏时间去重、排序，保留跨窗口的间隔。`intervals` 是间隔总数，`low1_count` 是最慢 1% 的数量（向上取整），`low1_fps` 是这些间隔平均秒数的倒数。窗口小于等于 100 个间隔时只看最慢一次。`valid=0` 时不读这些数值。这些数据只反映该窗口的上屏节奏，可能包含重复画面。
- `present-pacing` 在每 300 次完成的 VideoOut 拷贝，或约 5–6 秒内仍有呈现/拷贝反馈时，分别统计显示机会、上限延迟、真正的正呈现时间、重复环形缓冲画面、已确认或未知的来源。低运动菜单不必等 300 次。来源只计已确认提交的来宾绘制代次，不能当作像素变化或用翻页数代替实际显示确认。每段含前后台代次，回调可以跨越统计边界。

### 游戏内 FPS（Mac / iPhone）
- Mac Metal 4 Play 用 `G3_MAC_FPS_LIMIT` 选同一组固定帧率，默认 **30 FPS**，显式设为 `0` 可允许可变步长场景不限帧。窗口模式默认开启帧缓冲，设 `G3_FRAME_BUFFERING=0` 可关闭。可设 `G3_MAC_WINDOW=1 G3_MAC_FPS_LIMIT=30 G3_FRAMEGEN=1` 试用补帧。无窗口和不支持的帧率组合会拒绝开启。
- 用 `tests/mac_battle.py run` 对照同一程序时，传 `--fps-limit` 加所选帧率或 0。脚本会核对启动日志中的实际设置，忽略外部环境里的帧率上限和补帧开关。
- 用 `python3 tests/mac_battle.py analyze --log play.log --outputs 5581 7020` 复算指定战斗段。起止编号包含在内，须覆盖完整的 60 帧统计组，且前一帧有新绘制记录。报告分开列出新绘制 FPS、1% low、像素变化，以及帧间隔超过 60、70、90 FPS 各自时间预算的比例。
- 和 [GOW3rehooked](https://github.com/cuesta4/GOW3rehooked/tree/1b226a9) 一样，高帧率时用实际经过的时间推进游戏。两个平台都对相邻两次计时取平均，遇到暂停或长时间卡顿时清除历史。VideoOut 使用 [nxnative](https://github.com/seedds/nxnative) 的帧调度器，不限帧时使用零周期，仍等待真实 GPU 结果和画面复制完成。
- Mac Metal 4 显示新绘制帧率与内部渲染尺寸，例如 `58.4 FPS · 1280×720`。按 **F** 隐藏或恢复；启动前可设 `G3_FPS_HUD=0`。无窗口与跑分模式不创建 HUD。
- iPhone HUD 沿用 TouchNX 左上角的竖排样式。显示温度状态、实际上屏 FPS、内部渲染和上屏分辨率（如 `540p➞1080p`）、进程 CPU 与内存。内部尺寸来自完成的游戏绘制，输出尺寸来自已上屏的 drawable。缺少采样时显示 `--`。
- 帧率按整数显示。有补帧上屏时，性能模式显示 `30➞60 FPS`，FPS 模式显示 `30➞60`。箭头左边是上屏原帧率，右边是加上补帧后的总帧率。下方「补帧」一行显示补帧耗时（毫秒）。
- 慢帧统计最近 30 秒已上屏原帧的间隔，排除生成帧，间隔超过目标周期的 1.5 倍就计入。非整除刷新率按较长的刷新间隔计算。切换目标、旋转屏幕或暂停会重置统计。
- GPU 百分比按渲染与补帧的 Metal 4 执行时间估算应用负载。不同队列可能重叠，最高显示 100%。GPU 毫秒数按每次新绘制平均，补帧毫秒数按每次成功生成平均。只显示 FPS 时停止额外采样，动态分辨率的独立计时保持不变。

### 退后台、返回游戏与日志（iPhone）
离开活动场景时，停止获取 drawable 和接收新 GPU 提交；已提交的工作继续由
Metal 的真实反馈结束，游戏 fence 不会被提前置为完成。UIKit 不等待它。返回
活动场景时重新请求画面，音频输出在活动状态按需重建；Metal 等待的超时只算前台
活动时间。如果遇到真正的游戏 GPU 命令失败，会记录并停止，不会假装成功。

启动 App 后在「文件 → 浏览 → 我的 iPhone → 战神 III」可找 `log.txt`；
一次启动只写一份日志，切后台和恢复时继续追加，不按大小切分。分享按钮导出本次日志的快照。
下一次冷启动才把上次日志移到 `log.prev.txt`。诊断开启时间越长，文件越大。
启动行记录版本号、构建号和启动器打包的源码提交号。日志还记录后台/前台、在途
GPU、首帧，以及筛选后的 ARM64、GNM、Metal 与 VideoOut 实际诊断；
不保存任意客体文本、逐帧数据、存档、路径或凭据。详见
[日志格式和边界](../../docs/ios-device-log.md)。

在「文件 → 我的 iPhone → 战神 III」中，完整版和精简版使用 `save/`，
开场版使用 `opening/save/`。自动存档在对应目录的 `AUTOSAVE/SAVEDATA`。
在游戏的存档列表里，先点选一条记录，再点右下角的「载入」「新建」「覆盖」或「删除」。
上下滑动可查看更多存档，点「取消」返回。列表显示存档里的地点、难度、游玩时长和本地修改时间。
缩略图来自存档自带的 `icon0.png`，部分自动存档使用游戏标志。缺图时显示占位图标。
退出游戏后再复制整个 `save` 文件夹，以保留各存档的元数据。
要把自动档另存为独立的手动槽，参见[制作和导入练习存档](../../docs/checkpoint-zh.md)。

更新后首次启动对应版本时，应用会把旧存档从私有的 Application Support
移到上述目录。如果目标目录已存在，应用会提示先将其改名，避免覆盖。
Mac 回放和首战诊断仍使用各自的独立目录。

### Metal 4 手动对照（Mac / iPhone）

两端都只认精确的 `0` / `1`，未设置或无效值保留默认。iPhone 可写入
`Documents/env.txt` 后重启。两端普通 Play 使用[相同的提交和内存复用设置](../../docs/metal4-strict-native-play-defaults.md)。

- `G3_UNIFORM_SNAPSHOTS=0` 关闭只读常量复用，用于对照。默认开启，仅在同一编码器中复用映射和内容均未改变的常量。
- `G3_STRICT_BARRIERS=1` 在额外的客体边界结束渲染 pass；`0` 不增加等待。
- `G3_COMMON_COLOR_LOAD=0` 切到两端同一旧版诊断：需保留的目标继续 Load，
  否则清成洋红以标出没画到的像素。
- `G3_MAC_WRITER_EXPERIMENT=0`（历史命名）让两端注册目标的全屏写入改为同步等待。
- `G3_OUTPUT_PASS=0` 关闭[全屏填充与输出转换的合并](../../docs/metal-output-pass.md)，恢复分开提交和缩放。默认仅合并同一显示槽上相邻且完全覆盖的指定绘制。
- `G3_FILL_PAIR=0` 关闭[双目标填充合并](../../docs/metal-fill-pair.md)。默认在两个离屏目标互不重叠、格式和连续绘制均匹配时，以 Metal 4 颜色附件映射在同一编码器内执行两次填充。
- `G3_PARTICLE_PASS=0` 关闭[半分辨率粒子合并](../../docs/metal-particle-pass.md)，保留双目标填充。默认在第二张图填零、深度和材质检查通过时，让后续粒子混合沿用填充编码器。
- `G3_PARTICLE_DEPTH=0` 单独关闭[粒子深度合并](../../docs/metal-particle-depth.md)。默认在深度三角形和两个填充连续出现、附件检查通过时共用编码器，保留通道结束时的深度和模板存储。
- `G3_EXPOSURE_TAIL=0` 关闭[曝光末两级的线程组缩减](../../docs/metal-exposure.md)。默认在两笔绘制和缓存同步序列均匹配时使用一次 Metal 4 调度，仍写出 8×9 与 1×1 纹理并回读曝光值。
- `G3_EXPOSURE_REUSE=0` 关闭[曝光中间纹理复用](../../docs/metal-exposure-pool.md)。默认每种尺寸最多暂存两张已解除映射的私有纹理，GPU 完成读取后才能再次使用。1×1 回读与末两级计算开关独立。
- `GOW3_NO_MSAA=1` 将客体 2× 表面改为宿主 1×。iPhone 启动器里手动选过的采样数优先，恢复默认后重新读取环境设置。首战诊断包仍固定使用 2×。
- Mac Play 可用环境变量 `G3_DYNAMIC_SHADOWS`、`G3_SSAO`、`G3_MOTION_BLUR`、`G3_DEPTH_OF_FIELD`、`G3_BLOOM`、`G3_SOFT_PARTICLES` 分别控制上述六项特效，`0` 关闭，`1` 开启。用 `G3_REDUCE_TEXTURES=0` 关闭降低纹理。iPhone 请使用「画面特效」页。

### 启动像素校验（Mac / iPhone）

两端启动阶段的 CPU 像素校验默认关闭；同样在启动环境或 iPhone 的 `Documents/env.txt`
写 `G3_RENDER_READBACK_PROBE=1` 才开启。它检查最早的帧缓冲及深度/模板像素，
不会开启每帧读回；正常游戏必需的曝光、查询与同步不受影响。

### Metal 4 管线缓存（Mac / iPhone）

普通 Play 两端默认开启 `G3_PSO_ARCHIVE`（本机二进制归档）和
`G3_PSO_MANIFEST`（读 TSV 做启动预热）。各用 `0` 关闭或 `1` 启用，互不依赖，
跑分和首战诊断默认关闭两项。正常 Play 关闭启动预热仍会记录运行时已见到的
描述；不会读取、改写或迁移旧 Mac 的专用 JSON。iPhone 可写入
`Documents/env.txt` 并重启（启动环境优先）；Mac 设实际游戏进程环境变量。
归档关闭时使用原编译器，现存归档文件不删除。两平台设备目录和身份分开，不
共用归档文件。参见 [共用 PSO 缓存](../../docs/metal4-shared-pso-cache.md)。

普通 Play 启动时检查整份随包清单和本机 `pso_user.tsv`，按完整 Metal 描述去重。
`9ff786` 包共 13,762 条，包含已有的 96 条 2× 描述。即使本次选择 1×，也会准备
清单已有的全部管线。不会从 1× 推导新的 2× 或 4× 组合。Mac 和 iPhone 各自编译。

- 首次启动只编译本机归档中缺少的描述，每批最多 256 条，最多四个编译任务并发。
  每批写盘后用 Metal 按原描述回读、检查反射并发布收据和索引。重启时复用已完成
  的批次。已索引的管线在实际使用时才加载到内存。
- 准备进度按每个实际完成的编译更新，参考 nxnative 每 50 毫秒刷新计数。编译完成后
  继续等待归档写入和索引发布，再进入游戏；失败和取消按实际状态报告。两端共用这套进度。
- 游戏线程等到准备结束再运行。Mac 窗口和 iPhone 都显示进度。冷启动可能需要
  几分钟，请留在前台。iPhone 显示准备页期间会保持亮屏。中断后再启动会接着补缺。
  编译、存储或验证失败会记入日志，实际绘制时按原描述重试。
- 只关闭 `G3_PSO_ARCHIVE` 时，预热受内存常驻上限 1,024 条约束。关闭
  `G3_PSO_MANIFEST` 会跳过两份启动清单。仅实际请求成功才更新用户清单。

在「文件 → 我的 iPhone → 战神 III → shader-cache」可见两类文件，不纳入 iCloud 备份。

- `pso_user.tsv` 最多保存 32,768 条、64 MiB。本机记录与 nxnative 的 NVN 文件格式不同。
- `pso_archive/*.mtl4a` 存放本机 Metal 4 原生归档。应用私下保留校验记录，Metal
  只打开通过校验的隔离副本。索引丢失时按描述从已验证的归档恢复。运行时新增的
  管线仍按最多 64 条一批异步保存。退后台只请求写盘，是否完成取决于系统调度。

兼容的归档不再受 64 个文件或总计 96 MiB 的淘汰限制。单文件最多 256 MiB。
启动编译前至少需要 512 MiB 可用空间，写盘后保留 256 MiB 余量。换系统、设备或
着色器库后，只清理私有收据和文件摘要仍匹配的过期归档。保留无收据、改动过的
文件和符号链接。清理缓存不会删除存档。

正常启动会清理本应用上次遗留的 `com.apple.gpuarchiver/gpuarchiver-*` 工作目录。
如需单独测试冷驱动缓存，在 Mac App 的进程环境或 iPhone 的 `Documents/env.txt`
设置 `G3_RESET_GPU_CACHE=1` 后重新启动。此开关仅清理应用自己的 `com.apple.metal`
函数和库缓存文件对，保留 PSO 归档和使用记录。测试后移除该行，否则每次启动都会重置。
没有 Bundle ID 的 Mac 命令行程序不清理共享的 Metal 目录。

在 iPhone 的 `Documents/log.txt` 或 Mac 日志中查看 `pso-archive-plan` 的随包、
本机、去重、无效、已索引和待处理条数。`invalidSeed` 和 `invalidUser` 分别统计随包
和本机的无效行，合计为 `invalid`。`liveRecords` 是启动读取的本机变体记录数。
`pso-archive-prep` 记录恢复、实际编译、
回读验证及失败的条数。`pso-archive-session` 统计实际查询命中和缺失。
`pso-compile-session` 中 `prep`、`warm`、`demand` 和 `unkeyed` 分别统计启动归档、
后台预热、按需和没有可缓存描述的直接编译次数。`predicted` 统计本局接受的运行时
预测数，包含从归档取到的条目。`demandLive` 是 `demand` 中包含现场函数（bank 2）的次数。
其余按需编译仍要和原清单比对，归档失效也能导致它们重编。清单覆盖率和实际绘制命中率应分开看。
同次退后台的 `shader-live-session` 把绘制着色器和管线分开统计。Mac 回放
在等待测试归档完成时也输出这一行。`translatedVS` 和 `translatedPS` 是本次运行
新翻译的顶点和片段程序次数。`libraryWarm`、`libraryDemand` 分别统计在预热
和实际请求时，由已校验的现场记录成功创建的 Metal 库。`knownSource` 是两者中
启动时已有相同源码的次数。复用内存中的库、合并并发请求不会增加这些计数。
重启后可用已保存的源码重新创建库，同时命中原有管线归档。
`pso-archive-index` 记录实际查档次数 `probes`、索引指向但 Metal 拒绝的次数
`rejected`。固定封面、gamma 和 depth resolve 启动管线仍走原路径。

### 随 App 发的 PSO seed（Mac / iPhone）

打包与采集审核先查 `packaging/ios/pso_seeds/<完整 shader_id>.tsv`。该文件存在时，
编号不匹配、清单为空或条目无效都会报错。`9ff786` 图形包要求 Git 中的实采清单和
下方的 SpartanPort 转换清单都在，缺任一份就停止打包。含 1× 特化库的新包要求镜像
旁有同一编号的转换清单，见下方生成步骤。其他图形包缺少实采清单时
才检查 `packaging/ios/pso_manifest.tsv` 的完整编号。构建日志会显示通过验证的条数，
缺少匹配清单时会显示警告。
签名 App 将所选清单放在 `Game/pso_manifest.tsv`，所有内部渲染尺寸共用一份。
同目录 `Pair.plist` 固定长度、SHA-256 和着色器 ID。

对带预编译索引的图形包，Mac 和 iPhone 共用的打包步骤会在签名前
[推导渲染改写后的管线](../../docs/metal-pso-audit.md#forward-pso)。
构建日志先显示输入条数，再显示 `Play PSO rewrites` 的分类和最终条数。
只对缺项运行 Mac Metal 4 编译验证，已有完整清单时无需运行探针。
没有可用 Metal 4 设备的构建机应使用已经补全的配套清单。
打包不会写回输入。要单独生成或复核，可用原 App 的 Game 目录和配套图形包执行

```sh
python3.12 -B packaging/ios/update_pso_manifest.py --touchnx "$TN" \
  --image "$IMAGE" --pair "$GAME/Pair.plist" --predict-rewrites \
  --paired-output "$RUN/derived" > "$RUN/derived.json"
```

可同时传入 `--capture`。先合并实采，后推导并去重。`coverage` 和 `attribution`
只基于输入清单和实采，`predictions` 单列新增预测和编译拒绝数。
不传 `--predict-rewrites` 时更新脚本仍仅追加实采。
要复用结果，可将 `derived/pso_manifest.tsv` 作为转换镜像旁的
`<完整 shader_id>.tsv`。仓库实采表保持独立。

审计已有发行包时，先从同一份本地 App 取出完整 Game 目录。在 Mac 上使用
`G3_EOP_PROBE_BUILD=1` 的原生 Play 测试程序。以下命令从空应用缓存开始，保留系统
驱动缓存。两轮使用不同的新目录。每个目录预留足够的归档空间，首战后检查
`summary.json` 的 `run_ok`、`pso_audit` 和 `raw_720`。

```sh
for samples in 1 2; do
  set --
  if [ "$samples" = 1 ]; then set -- --single-sample; fi
  python3.12 -B tests/mac_battle.py run --binary "$PLAY_TEST" --rom "$ROM" \
    --shaders "$IMAGE" --pair "$GAME/Pair.plist" --bundle "$GAME" \
    --credits-movie --fps-limit 0 --timeout 1800 --pso-audit "$@" \
    --run-dir "$RUN/cold-$samples" || exit 1
done
python3.12 -B packaging/ios/update_pso_manifest.py --touchnx "$TN" \
  --image "$IMAGE" --pair "$GAME/Pair.plist" \
  --capture "$RUN/cold-1/pso_seed_capture.tsv" --capture "$RUN/cold-2/pso_seed_capture.tsv" \
  --paired-output "$RUN/patch" > "$RUN/audit.json"
```

`--paired-output` 自动核验与 Pair 同目录的原清单。新目录只包含更新的 Pair 和清单。
复测时为其配回同版本的 boot-linked.bin、patches.bin、content.bin，在新的空目录重复
上面的回放。检查首战入口 660 帧和计时窗口 720 帧，保留再次发现的缺项。转换包确认
通过后，用合并的清单更新原构建输入的 `<完整 shader_id>.tsv`，核对重新打包选出的
清单摘要。保留 `audit.json`，它按记录序号和描述摘要列出归因、原记录及采集顺序。
不要编辑已签名的 App。详见[首战管线审计](../../docs/metal-pso-audit.md)。

新生成的外置 `shaders.img` 不含管线清单。迁移时，启动器也接受配对中明确列出的
旧镜像（旧布局与成员逐项认证），但仍只使用 App 内的 seed；已有合格旧镜像
无需重下，也不会为了清单变动重建本机 PSO 缓存。两份输入各限 32,768 条、64 MiB。
运行时不按着色器组合猜测其他管线。仅当同一段 PM4 的下一次绘制只改混合或写掩码时，
才允许提前准备该描述。每局最多接受 8 个，最多 2 个在途，实际绘制优先。
seed 只是预热建议，实时绑定、着色器选择和归档校验照旧。它接受 guest、supplement
的固定导出和配对 `prebake.bin` 内以 SHA-256 定位的库（bank 3）。每次都检查阶段。
运行时生成的变体（bank 2）、代码、设备归档和缓存地址不能写入 seed。

#### 重新生成 SpartanPort 战役管线和离线着色器

`9ff786` 图形包沿用仓库中按它的完整 `shader_id` 配对的 365 条实采记录和
13,643 条 SpartanPort 预测。两者合并去重后，App 带 13,762 条预热描述。
下面的流程会生成**新的图形包和配套清单**，不会替换这份旧包的清单。

使用支持 Metal 4 的 Apple Silicon Mac、iPhoneOS Metal 工具链和构建原包的 Play 依赖。
输入为 [CUSA01623.spm 固定版本](https://github.com/FelipePrado0/SpartanPort/blob/e5a68b43f692023cdc3ad9fb59a5b39b2d480358/shaders/CUSA01623.spm)、
CUSA01740 本地游戏目录、与原包 `prebake.bin` 一致的 `required.json`，
以及 `9ff786` 的图形包和签名 App 内的 Pair。工具核对 SPSM 的版本、长度和 SHA-256，
并逐个检查本地程序的字节和配对库的索引。工作目录和 iPhoneOS Metal 缓存会频繁读写小文件，
宜放在已配置的本机 SSD 构建目录。`--out` 指向尚不存在的结果目录。

```sh
python3.12 -B packaging/ios/spartan_pso.py \
  --spm /path/to/CUSA01623.spm --touchnx "$TN" --deps "$DEPS" \
  --image /path/to/shaders-9ff786.img --pair /path/to/Game/Pair.plist \
  --dump "$DUMP" --requirements "$REQUIRED" \
  --work "$WORK" --cache "$IOS_METAL_CACHE" --jobs 6 --out "$OUTPUT"
```

- 片元程序使用录制时的采样器和纹理描述。转换器从本地 GCN 程序恢复着色器，
  用配对库的寄存器布局和 SPSM 中的资源表重新生成变体，逐项核对展开结果和特化条件。
  绘制关闭的第二个颜色附件按空寄存器处理。缺少的顶点变体使用本地程序头、
  录制的顶点格式和缓冲区步长。
- 视口方向会改变 Play 对顶点函数的选择。固定函数不带裁剪变换时，若取数方式
  唯一对应一个带变换的离线库，同时预热该路径。录制的纹理类型与配对模板不同时，
  也预热固定片元函数绑定失败后重新选库的路径。报告中的 `additional_variants`
  单独统计这些新增描述，每条源记录只计一次。
- 1× 下读取多重采样纹理的片元库保留客体 MSAA 描述，在索引里以类型 3 标记。
  它只供 1× 绘制使用，Metal 导出仍是片元函数。原库保留，2× 绘制不会选到这类变体。
  两端仍按实际代码、寄存器、取数方式和资源绑定检查兼容性。
- 转换后核对新增 GCN 和 Metal 参数布局，用 Play 解码器和 Mac 原生 MTL4Compiler
  验证每个唯一候选。`conversion.json` 分别记录源行数、去重数、跳过原因和编译结果。
  `spartan.tsv` 只含转换得到的预测，按完整编号命名的清单还包含原包的实采记录。
  可重复传入 `--capture /path/to/pso_seed_capture.tsv` 比较旧包的固定库描述，
  这些记录不会加入转换结果。设备本地的动态函数需要另用原始变体记录检查。
- Spartan 转换器导出的图形包名为 `shaders-<指纹前六位>.img`，例如 `shaders-cecd1c.img`。
  编号取自 `conversion.json` 的 `fingerprint`，与 Play 选包界面一致。
  保持该镜像和 `<完整 shader_id>.tsv` 在同一目录，用该镜像作为
  `--play-shaders` 重建 Mac 和 iPhone Play。打包器检查清单身份、库和阶段，
  缺少配套清单会报错。签名后的 App 内含清单，设备只需配套的外置图形包。
  原始采集、生成的库、新清单和设备缓存均留在本机。旧版离线顶点编译中间文件
  `G3SB` 已从 v2 改为 v3，重新生成即可，旧图形包不受影响。

普通 Play 开启性能诊断（`G3_METAL_STATS=1`）后，从运行所用的 `shader-cache` 取
`pso_diagnostic_capture.tsv`（iPhone 在“文件”可见，Mac 在既有私有缓存路径）。
也可在 Mac 启动环境或 iPhone 的 `Documents/env.txt` 显式设置
`G3_PSO_CAPTURE_SEED=1` 单独采集到 `pso_seed_capture.tsv`。显式设置优先，设为 0
关闭两种采集。基准测试仍需显式启用。两份文件格式相同，各自只在有记录写入时更新。
这是本次会话成功请求的固定库和预编译库 PSO，保留首次遇到顺序，不把后台预热、历史
`pso_user.tsv` 和 live 描述混进来，也不声称每个请求都已绘制。每次采样后把捕获
文件另存再跑下一轮，用文件修改时间和图形包身份核对来源。

用 `python3.12 -B tools/ios_pacing_evidence.py log.txt` 读取每类计数的最后一次快照，
退后台多次时不要累加。按需慢调用和 guest flip 间隔的重叠按阶段列在
`demand_by_stage_ns`。查看 `trace_limits` 确认记录有无截断。诊断日志另有
`Metal 4 first use`（新翻译）和 `live-variant-draw`（已编码绘制首次接受该记录）。
这些编号用于查找需要补的[离线变体](SHADER_COVERAGE.md#add-combat-materials-to-an-older-bank)。
同一编号可有多套绑定，不能仅凭编号推导 Metal 描述，也不能把本机函数直接写入清单。

先检查，不写文件：

```sh
python3 packaging/ios/update_pso_manifest.py \
  --touchnx /path/to/touchnx --image /path/to/shaders.img \
  --pair /path/to/Game/Pair.plist --capture /path/to/pso_diagnostic_capture.tsv
```

Pair 含 `bundled_pso` 时，默认校验并比较同目录的 `pso_manifest.tsv`。缺少原清单
或摘要不符时停止。旧格式 Pair 默认使用仓库清单。指定 `--base` 可单独审核另一份
同图形包的清单。`--paired-output` 始终使用原 App 的清单。
按首次遇到顺序重复 `--capture`。合并时先保留原清单，再按完整管线描述去重，
相同描述只保留首次出现的调用标签。同一着色器组合的采样数、混合状态或顶点布局
不同，仍会分别收录。审核通过后用工具输出的 64 位 `shader_id` 命名文件，
对于 Spartan 转换生成的 1× 图形包，把镜像旁的 `<完整 shader_id>.tsv`
同时传给 `--base` 和 `--output`，以保留全部预测并原子追加审核过的实采记录。
保留这批记录以便同一编号的镜像重新转换后再次合并，`spartan.tsv` 只存预测。
对于仓库管理的实采清单，将 `packaging/ios/pso_seeds/<完整 shader_id>.tsv`
同时传给 `--base` 和 `--output`，避免混入预测。
不要用图形包文件名中的六位短编号。工具需要原配图形包和
`Pair.plist`，核对整个图形镜像、`shader_id`、静态库导出及阶段，再检查
描述字段；旧 `pso_user.tsv` 的设备标识不足以证明来源，不能直接转入。
捕获文件可编辑，不是不可伪造的运行证明。运行时仍用正式 Metal 描述解析器
重建、往返验证并校验阶段。一个 seed 只对应一个精确 shader_id；
换图形包后请重新收集，不复制旧条目。默认版本库 seed 若绑定其他图形包，
打包和更新时不继承它的记录，不阻止新版本构建；手工指定不匹配的 seed
或 `--base` 仍会被拒绝。以后更新清单只重打 App，`--play-shaders` 可复用同一无清单
图形包；`--play-legacy-shaders` 指定本次仍接受的原发行旧镜像。首次迁移如果把含 TSV 的
旧镜像传给 `--play-shaders`，打包器会另存无清单版本并自动记录旧包配对，不改原文件。
也可用 `shader_image.py --touchnx ... --image 原包 --strip-legacy-pso --out 新包`
单独制作无清单镜像。去掉旧成员不改基础着色器哈希/短编号，但改变镜像整体 SHA；
发布必须附配对正确的 App。无需签新设备归档或将归档提交 Git。

参考：nxnative `ae275e9e` 的 `dm/gfx/nvn/nvn_mtl.m` 与
`7a47d1c5e`；TouchNX `d3e2fc38` 的
`adapters/nxnative/tools/merge_pso.py`（收集后的扩展表实例 `e0924634`）。
nxnative 的实际 seed 更新 `58f74014f`（#261）只将 1.4.3 的 M2 iPad
指定路线捕获按首次顺序收录，明确不宣称整游戏覆盖。GOW3 也保留采样边界，
保留 GOW3 的 Metal 4 后台预热实现；iPhone 准备界面沿用 TouchNX 390c2b35 的
黑色进度页布局，不移植 TouchNX 的系统后台编译授权或跨阶段估时。

### Graphics integrity and startup

A fresh Play Pair.plist pins the volume index and the shader library,
native supplement, manifest, seed, per-recipe bytes and prebake index.
Startup verifies the data it reads; the large prebake bank is not scanned.
The loader authenticates the exact retained prebake header and lookup
tables before using their per-object GCN and Metal payload hashes.
Lazy reads use the same open file descriptor and verify object data
before use. A short graphics fingerprint is a label, not a trust anchor.
Older Pair.plist files without the member schema do one complete SHA-256
scan at launch; malformed new schemas are rejected, not downgraded.
Offline packaging and signing still verify the complete image hash.

On the 741,204,666-byte B22 graphics pack, the measured prebake index is
12,091,096 bytes. Native/Metal and other eager assets sum to about 40 MB;
including the two current index consumers, the fast path reads about 64 MB
of logical graphics payload before gameplay. This does not include
filesystem overhead or first-use shader reads. Three warmed filesystem
runs per arm on the Mac mini (same image, no device/UI/GPU initialization)
measured 49.13–49.64 ms for volume verification plus both table loads
versus 379.83–408.19 ms for the legacy path. This is not iPhone boot time.

### Play audio during slow frames

Mac Play and iPhone use the same per-port FIFO. At 48 kHz and 256 frames
per block, playback starts with eight real blocks (42.7 ms of audio, about
37 ms to collect after the first block). After an empty queue and a gap of
at least two periods, Play refills and fades in over 96 frames (2 ms).
A longer stall can still be audible. A buffer return alone does not prove
that the device has run out of samples.

The dedicated `brbDriver` thread requests a preemptible 2.5 ms CPU budget
per guest period. The `audio-deadline` line reports the kernel status and
actual budget. Late batches catch up with at least 85% of a period between
wakes. Other guest threads retain their usual scheduling. The device callback
only releases buffers and updates counters. Audio statistics omit inactive
iPhone sessions and report pending prefill blocks as `priming`.

### iPhone audio recovery without a game overlay

Game audio mixes with music from other apps. Starting or stopping music
should leave the game audible. After a system interruption ends, a running
game resumes audio when its scene is active, even if iOS recommends against
resuming media playback. The game listens for resumption recommendations
on iOS 27+ and interruption notifications on iOS 26. Duplicate notifications
do not mute the game. Entering the background deactivates the session.

After a private output disconnects, park game audio until the same device
returns. Never automatically switch to the speaker or override the volume.
A current system interruption or media services loss still blocks output.
After a media reset, use Play or the system unmute gesture to restore sound.
Ordinary game and controller input does not release these holds.

### Resident draw PSOs and demand-first prewarm

The shared Metal 4 renderer uses the vendored nxnative exact byte-key hash
map for indexed draws (152-byte key) and post-processing (48-byte key).
These maps grow on demand up to the prior budget of 1,024 each. Under
pressure the second-chance ring removes one older owner, never the whole
map. The shared descriptor cache also retains its previous combined
budget of 1,024 completed render/compute states, comparing full exact
descriptor bytes. Resident entries are kept in addition to the refs
owned by the draw, replay batch, and GPU flight through completion.

Live translation slots allocate a fresh token on replacement. The indexed
view retires all obsolete keys for that token immediately, on either
shader side, and drops both reverse links on retirement or pressure
eviction. This prevents stale generations and their key metadata from
growing with time. No Apple model/OS-specific count or estimated Metal
driver byte cost is assumed. The vendor hash table's behavior on bucket
allocation failure is unchanged.

At startup, disk batches contain only verified manifest rows. The resident
cache stays empty until demand or PM4 lookahead. Runtime lookahead has
two slots (one active, one queued) and admits at most eight jobs per run.
A distinct exact MSL request can
proceed while another is compiling; the same one joins a single publisher.
The bank lock only guards ownership, not native compilation. Following
nxnative 7385d9c7 `pso_pend_slot/start/take`, a draw takes an exact
queued descriptor and builds on the demand path, or waits only for the
same native compile that already started. New speculation yields to
active demand. A verified draw may retry a failed speculative decode
or compile once on the demand path, never as a second speculative job. Screen teardown cancels queued work without waiting on
Metal. On a static geometry cache miss the renderer may inspect the
next draw in the same PM4 chunk (64 packets, 512 words at most). Only
a blend or write-mask change with unchanged active attachments qualifies.
The worker receives a copied Metal descriptor and no guest pointers.
Indirect commands, predicates, barriers or changed shader registers stop
the scan. The draw always resolves its own actual state.

Fixtures cover 65,536 exact keys churning through the validated budget,
hot-key residency, independent GPU-flight refs, repeated two-sided live
token retirement, index bounds, demand priority, and byte-identical
checked live output with a warm archive.
