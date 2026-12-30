# Community app — first-run ARM64 preparation

The community preview uses the **same native launcher, icon, artwork, fonts and
settings** as the local build. Only the preparation backend changes. It includes
no dump, prepared guest image, generated game C, game AOT library, saves or shader
cache. Those are generated only on the player's Mac from their selected dump.

## For players

1. Download the **macOS ARM64 community ZIP** from
   [Releases](https://github.com/xPXavierx/gow3-macos-arm64/releases).
2. Extract the release and move `God of War III.app` to Applications. For a
   locally built portable app, keep it beside `GOW3-Data` on a writable volume.
   Open the app and allow access to that volume if macOS prompts you.
3. Select your **extracted, plaintext dump folder**, containing `eboot.bin`,
   `sce_module`, `sce_sys` and `EXEC`. PKG/ISO extraction/decryption is not included.
4. Choose settings and click **Play**. The first preparation runs automatically,
   displays its progress and starts the game when ready. Leave several minutes
   for the first compilation. No Terminal, Xcode, Command Line Tools, Homebrew,
   separate Python installation, Rosetta or preparation-time internet is required.
5. Future launches reuse the locally prepared result. Changing internal render
   resolution or engine cap can prepare another profile; matching compiled objects
   are reused. Language, dump folder and all settings persist.

The first launch indexes shader sources in your dump and prepares a partial corpus
of known render descriptions locally before gameplay. No game shader code or GPU
binaries are bundled. The asset index and compiled results are reused.
Known graphics shaders/pipelines are prepared before game startup. New variants
wait when required, preserving complete draws; the first encounter can still
pause. The persistent cache reduces repeated compilation. This is separate from
the ARM64 CPU preparation described above.

**Requirements:** Apple Silicon, **macOS 26 or later**, compatible extracted dump,
plus at least **3 GB free on the data volume** for initial preparation. The
upstream build was tested on M3 Max. The portable CUSA01740 build reached
the main menu on M2 with 1080p output and MetalFX Quality. The full campaign
remains unverified.
Start with 1080p on slower GPUs. 4K output does not imply a 4K physical display.

**Game version tested:** God of War III Remastered, **CUSA01623 v1.02**.
The app checks SHA-256 of `eboot.bin`, `libc.prx` and `libSceFios2.prx` before any
compilation or boot. The tested executable is:

```text
d85c8135d330c3b601bf5dc3f1dd86bd6119fb8a9fce372bed2c9785f9a79299
```

**CUSA01740 in this source build** uses the same two module hashes and its own
`eboot.bin` SHA-256 value.

```text
4e399baa5362f47be0066aaed208d7352f1fb43e590b74be3a639a392120f396
```

Both extracted SFOs report `APP_VER=01.00`. For CUSA01740, the launcher
requires the exact executable above. It locates patch sites by signature in
the selected executable. The XML version tag identifies the patch definitions.
The original dump stays read-only. Other title IDs and module revisions remain
blocked. The upstream 0.4.22 app predates this additional profile.

The CUSA01740 renderer uses the bundled pipeline descriptions with a local
asset index and cache under `User/cache/CUSA01740`. The signed community
feed and recording of contributions remain specific to CUSA01623.

**A different CUSA01623 executable (opt-in)**. After checking the title/region, required
module hashes and game data, the launcher offers **Cancel** or **Continue anyway**
when only `eboot.bin` differs. The warning displays the executable SHA-256 and
explains that this build has not been qualified. Continuing attempts local ARM64
preparation; it does not guarantee campaign compatibility or bypass the loader's
format, patch-signature and coverage checks.

Approval is saved in
`~/Library/Application Support/God of War III ARM64/accepted-executables.json`,
keyed by the full executable hash. It survives replacing/updating the app and is
independent of the preparation recipe. An update may require recompilation, but
the same approved executable does not require renewed approval. A different
executable requires its own confirmation. Saves and settings are preserved.

The PR's manual JSON format remains supported for advanced users:

```json
{"eboot.bin": ["<full lowercase SHA-256 of the executable you accept>"]}
```

No approval is bundled with the app. `libc.prx` and `libSceFios2.prx` remain strict;
other title IDs/regions and mismatching modules cannot be approved. The launcher
rechecks the selected dump before saving approval, logs `DUMP_OVERRIDE:` on use,
records `player_accepted` at profile readiness and keys prepared code under
`Prepared/<recipe>/<sha256[:16]>/`. Delete the approval file to revoke approvals.
Shader-cache clearing preserves this file. Malformed JSON gives a localized
recovery message instead of a raw error key. This extends danielgpinheiro's
[PR #7](https://github.com/xPXavierx/gow3-macos-arm64/pull/7).

**Signing:** this community release uses local ad-hoc signatures. It is **not
Developer ID-signed or notarized by Apple**. macOS may require approval through
System Settings → Privacy & Security → Open Anyway after the first opening
attempt. Only approve a trusted download; do not disable Gatekeeper.
[Apple's explanation](https://support.apple.com/en-us/102445).
An ordinary Developer ID/notarized release is still pending a maintainer's signing
certificate/account; no such identity is installed on the test machine.

On the first brightness screen and in the main menu, follow the button shown
by the game. **CUSA01740** uses **Circle (○)**, mapped to **Left Shift**.
For a **Cross (×)** prompt, press **Space**. Enter opens Options.

## Community shaders

The updated **Community shaders** panel explains receiving the official catalogue
and sharing discoveries. Downloading needs no GitHub account; contributing needs
a GitHub login and a manual attachment/confirmation in the browser. **Update official
catalogue** downloads/verifies only; preparation runs when you click **Play**.
Compiled results are local to your Mac and reused. Submissions require review before
signed distribution and do not include dumps, saves, logs or compiled GPU programs.

See the [player guide](../../../docs/community-shaders.md)
([Português brasileiro](../../../docs/community-shaders.pt-BR.md),
[Español](../../../docs/community-shaders.es.md)). It includes availability: the
updated panel is available in release 0.4.20.

## Settings and data

- English on a fresh install; English, Brazilian Portuguese and Spanish thereafter.
- 720p/1080p/1440p/4K, native or spatial MetalFX Quality/Balanced/Performance.
- 60 FPS or Unlimited (upstream 240 FPS engine profile plus FIFO V-Sync).
- With the 60 FPS cap and frame generation off, the launcher temporarily selects a matching 60 Hz mode
  on the main display, preserving resolution and Retina scale. It restores the
  previous mode at exit. The public CoreGraphics configuration is app-scoped,
  so macOS also restores it if the helper crashes. If no matching mode exists,
  the launcher keeps the current display setting and records the reason in the
  session log. Unlimited does not change the display refresh rate.
- Retina fullscreen, Game Mode metadata and V-Sync stay enabled. macOS controls
  actual Game Mode, including remembered manual opt-out.
- No frame generation. The launcher HUD switch controls both Apple's Metal HUD
  and the game diagnostic overlay, including render dimensions and MetalFX status.
  Turning it off hides both diagnostic overlays.

By default the launcher stores preferences, saves, caches, logs and generated code in

```text
~/Library/Application Support/God of War III ARM64
```

**Portable builds** use `GOW3-Data` next to the app. Keep the app and this
directory together on a writable volume. The launcher stores session temporary
files under `Temp` and skips the automatic online catalogue check in portable
mode. The explicit `--support` option takes precedence. To start a saved
configuration directly, run `open "God of War III.app" --args --play` with
the launcher closed.

Cancel stops preparation and its compiler subprocesses. Play retries safely,
reusing completed objects. A failed/incomplete profile is not launched. Updating
or moving the app preserves settings and saves; a changed preparation recipe gets
its own cache. The launcher can run from a read-only app bundle.

Use **Open logs** for the session log. Preparation logs are under
`Prepared/<recipe>/<dump>/Base` and `Profiles/<profile>` inside the same data
folder. An incompatible dump, missing files, low disk space or failed preparation
gets a localized message. Do not upload game files, generated C/libraries, saves
or full raw logs in public issue reports; include the error text and sanitized
hardware/OS/profile details instead.

## Packaging from source (maintainers only)

Build the pinned runtime, renderer, patched MoltenVK and native scanner/recompiler
using the existing macOS guides. The player does **not** perform these steps.
Use a clean recompiler checkout plus the retained CPU patch, not experimental local
changes. The tested native tools use Zydis 4.1.1 and Zycore 1.5.2.

1. Compile `Launcher.swift` as usual. Create a relocatable runtime staging bundle
   with `build_app.py --runtime-only` instead of `--profiles`; the standard assets in `launcher/assets` and existing title font reproduce the
   same local-app design without private Desktop paths. This stage contains no generated game profiles.
2. Obtain the official **Zig 0.15.2 aarch64-macos** toolchain:
   `https://ziglang.org/download/0.15.2/zig-aarch64-macos-0.15.2.tar.xz`.
   Verify archive SHA-256
   `3cc2bab367e185cdfb27501c4b30b1b0653c28d9f73df8dc91488e66ece5fa6b`
   before extracting. The compiler, headers and linker are bundled, not downloaded
   at first game launch. Apple SDK files are not redistributed.
3. Package the community app:

```sh
python3 packaging/macos/launcher/build_community.py \
  --runtime-app RUNTIME_STAGING.app --launcher NATIVE_LAUNCHER \
  --tools AOT_TOOLS --recomp-source PATCHED_RECOMP_SOURCE \
  --decoder-include ZYDIS_ZYCORE_INCLUDE --decoder-source ZYDIS_SOURCE \
  --zig EXTRACTED_ZIG_0_15_2 --out 'dist/God of War III.app'
```

The builder excludes private Profiles, checks ARM64 tools/system dependencies,
adds pinned toolchain/recompiler sources/licenses, generates all resolution patch
presets, seals a preparation recipe and rejects known game-derived/private file
names. Keep the exact tagged source and dependency patches in the repository; see
[developer sources and patches](DEVELOPMENT.md).
The stock builder emits ad-hoc signatures, not notarization.

Pass `--portable` to `build_community.py` for a portable build. To check a local
CUSA01740 dump against all generated presets, run the following from the repo root.

```sh
GOW3_CUSA01740="/path/to/extracted/dump" python3 -B -m unittest discover -s tests -p test_community_preparation.py
```

## Preparation integrity and execution model

`session.py` keeps one session lock across preparation and play, validates the
selected dump and invokes `community.ensure_profile`. The scanner constructs the
module link/image/function inventory directly from this player's files. The
selected resolution/FPS patches are applied before C generation. O2 compilation
retains FP contraction off, strict aliasing off and the checkpoint's no-poll-hook
policy. The resulting thin ARM64 dylib is locally signed and checked.

Cached objects and ready profiles are content-verified. A complete marker is
committed only after generation, compilation, linking, signing and another dump
check all succeed. Recipe changes invalidate incompatible generated code. First
launch of each selected profile compiles ahead of game execution; during gameplay
`BB_JIT=0` and the strict native runtime reject CPU fallback. PS4 GPU commands and
shaders still go through the Vulkan/MoltenVK graphics compatibility backend.

The UI calls the **same shared `run.py`** as the private launcher, preserving the
original texture readback, initialization, patch validation, save backup and GPU
optimization policies. No reduced texture quality or renderer rewrite is introduced
by community packaging. Full-campaign correctness and other-Mac performance are
not established by the bounded first-run/boot tests.
