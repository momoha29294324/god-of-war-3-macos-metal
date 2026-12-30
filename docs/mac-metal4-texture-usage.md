# Mac Metal 4 texture usage experiment

The original experiment used full CUSA01740 on an M2 mini at `af7384b`.
Keep diagnostic apps, game inputs, outputs and generated shaders private.

## Shared Metal 4 integration

The follow-up at `0cb09bd` is integrated with the shared Apple core at
`89df1a5`. Both targets use the same texture ownership and descriptor code.
`legacy` remains the default. Select `exact-color` or `adaptive` explicitly
for experiments. The previous eight Mac runs (ABBA and BAAB, 720p 2×)
measured 56.124 → 58.618 different images/s and median GPU feedback of
16.300 → 14.626 ms/output on a 30 Hz display. Those measurements apply
only to that earlier binary. The original experiment is documented after the new results.

Replay records the physical destination inside each label store's mapping
lock. The GNM worker consumes ordered write notifications before reusing
an owner. A different guest mapping changing during interrupt delivery
must leave unrelated surfaces intact. Noncontiguous backing or a notification
overflow invalidates conservatively. Render and depth stores invalidate
overlapping owners, including derived resolve sources.

Run `test_mac_texture_owner`, `test_mac_window`, `test_ios_event_stop`
and the flight retirement tests before a battle. A shutdown that interrupts
a pending flip wait suspends the DCB. A timeout, a failed write or an invalid
wait still fails the run. Capture and compare the two linked SDK builds with
`tools/audit_shared_metal_core.py` to verify the compiler inputs and symbols.
Device gameplay, a change of default and sustained 60 FPS each require
their own evidence.

## M2 pass split retest

`c796cdf` first called nxnative's `pass_split_draws()` during Replay
initialization. The helper caches its first result. The Mac launcher set
the M2 value of 64 after `prepare:`, leaving Replay at 256. The separate
`cut=64` log field controls cuts after an encoder ends. The effective
threshold for splitting a long active pass appears in `split`.

`b76d4db` sets the M2 default before preparation and respects overrides.
The battle runner checks the effective threshold against the host value
when both are available. Reprocessing the two pre-fix runs exposes the
mismatch. The original executable only reported the host value.

Each run used a fresh save, the credits movie, the same full CUSA01740
assets, a 30 Hz window, 720p and 2× MSAA. The first four rows used
`exact-color`. Runs 1–4 followed old / pre-fix / pre-fix / old. Runs
5–8 used one signed executable with default / `--pass-split 256` /
`--pass-split 256` / default. Forced settings are diagnostic controls.
Run 9 separately checks the default `legacy` texture mode.

| Program and split | Distinct images/s per run | Mean | Rendered FPS | Splits/output | Commits/output | Draw calls/output |
|---|---:|---:|---:|---:|---:|---:|
| Original `0cb09bd` | 57.813 / 58.779 | 58.296 | — | 2.65 | 7.03 | 1941.6 |
| Before fix `f522eff`, 256 | 56.065 / 56.940 | 56.502 | 56.276 | 0.81 | 5.21 | 1966.3 |
| Fixed `b76d4db`, 64 | 58.659 / 58.687 | 58.673 | 58.782 | 2.87 | 7.27 | 1927.4 |
| Same executable, explicit 256 | 54.691 / 57.185 | 55.938 | 55.566 | 0.85 | 5.26 | 1993.7 |
| Fixed, legacy textures, 64 | 55.880 | 55.880 | 55.789 | 1.09 | 5.12 | 1970.6 |

All runs reached anchor 3101, acknowledged 38 battle inputs and changed
660/660 images across the eleven profiling blocks. Means are arithmetic
averages of run rates. Rendered FPS uses all 720 fresh outputs with no
generated frames where the separate telemetry exists. The slowest sliding
60-output windows in the two fixed `exact-color` runs measured
50.20 and 50.42 FPS. Draw counts vary. The restored threshold
recovers the earlier average in this scene without establishing sustained
60 FPS. The original run 4 had a concurrent build in the intro only.
Compilation was paused before combat. The fixed-binary comparisons began
after the build and all 201 tests completed.

Seven linked core objects match byte for byte across the launcher fix.
The three builds share the same 37 AOT object hashes and embedded offline
Metal package. The mobile runtime and its defaults were unchanged. Local
evidence is under `mac-full/mac-core-check-20261224-0206/RESULTS.md` in
the CUSA01740 build directory.

## First battle on the shared core, 2026-12-24

**Correction.** Replay cached a pass split threshold of 256 for all three
runs below. The launcher printed 64 after that first read. Retain these
results for coverage and use the [M2 retest](#m2-pass-split-retest) for
performance at the intended setting.

One signed Mac executable at `f522eff`, SHA-256
`c19f32f74ac5fe23adb1d932d2ff7777121f63bb8ced4e7ae9b9d39bf5e25754`.
Each mode ran once with a fresh save, full CUSA01740, the credits movie,
a visible 30 Hz display, 720p and 2× MSAA. All three runs reached anchor
3101 and passed the strict allocation and exit checks. All 38 battle commands
were acknowledged in each run. The earlier prelude input at offset −6
preceded anchor detection and was skipped in all three runs.

| Mode | Rendered FPS | p95 ms | Lowest FPS over 60 outputs | Different images/s | GPU ms/output | Draw calls/output | Minimal descriptors |
|---|---:|---:|---:|---:|---:|---:|---:|
| `legacy` | 49.801 | 23.64 | 45.438 | 49.916 | 16.635 | 2041.3 | 0 |
| `exact-color` | 55.319 | 22.90 | 47.334 | 55.462 | 14.493 | 1964.1 | 7927 |
| `adaptive` | 53.486 | 24.17 | 46.886 | 53.358 | 14.785 | 1974.2 | 7951 |

Each run covered 720 newly drawn outputs with 720 pixel changes and zero
generated frames. Rendered FPS and frame intervals use those 720 outputs.
Different images/s, GPU feedback and draw counts use the 11 complete
60-output profiling blocks. Descriptor counts cover each whole run.
The earlier shared build `8c95e32` measured 51.200 rendered FPS. Final
captures show different battle states across the three runs. There is
no frame-for-frame equivalence claim. One run per mode cannot establish a speedup
or sustained 60 FPS. Adaptive storage upgrades occurred only in the fixture.

The 199 selected tests passed. Real arm64 SDK link receipts match on the
seven core source sets and 299 G3V1 records. Device performance remains
unmeasured. Local logs and the full comparison are in
`mac-full/integration-0cb09bd-20261224-0137/RESULTS.md` under the CUSA01740
build root.

## Scope and mode controls

| Mode | Behavior | Boundary |
| --- | --- | --- |
| `legacy` (A, default) | Existing descriptor usage | No policy change; game unchanged when no switch is set. |
| `exact-color` (B) | Original aeb0f2d concept, narrower verified prerequisites | Only Apple5, private 2D/2DMSAA BGRA8 linear/sRGB 1×/2×, one mip/slice, exactly ShaderRead|RenderTarget plus baseline PFV. Other features keep existing usage. |
| `adaptive` (C) | Same B eligibility plus live source/resolve epoch checks and a guarded usage-upgrade transaction for the supported private, single-sample view case | Current GNM geometry, sampling and resolve names only request the same BGRA layout when minimally allocated. A signed run can therefore produce no storage upgrades; a controlled private-array fixture forces and verifies the actual transaction. No legal scenario is added to game inputs. |

Mac runner `--texture-usage legacy|exact-color|adaptive`, with mutually
exclusive legacy alias `--exact-color-views` for B. Inherited overrides are
cleared and the requested/actual mode, measured allocation counts, fallback
reason and physical window association are logged. Only the instantiated
resource descriptor proves mode selection; it does not prove implemented
compression. Streamed counters do not add synchronous GPU waits.

## Source and lifecycle mapping

- [Exact slice and reference table](../packaging/ios/third_party/nxnative/README.md):
  public `0c679a982d70d043a5d824ca625557f18e237d4c`,
  `nvn_mtl.m` blob `f19bfd6843d5bbd4a2c655b294b784edf5336772`;
  `nvn_owner.m` blob `b93d7c85bf5101f03b5c82c619749031c7049ba5`.
  The 20-line format helper is copied verbatim; the tested exact pair and
  same-format cases, including BC pairs, are queries, not a claim that BC
  is optimized or that all formats can create an arbitrary Metal view.
- `Screen.m::surface:` and `TextureUsage.h`: actual format, existing
  dimensions, safe multiplication and host/guest sample count, storage,
  depth, Apple5, usage; generation/physical validation stays with replay.
  `Geometry.inc` accepts only the BGRA pair on primary/second before any
  new encoder; ambiguous formats are errors, not color-space changes.
  There is no cross-layout operation between primary/secondary binding.
- `Material.inc` and `G3Screen::colorView`: existing sampler rules; the
  adaptive resolve cache verifies the actual source object, render-write
  epoch and existing physical registration. Loading is still ordered; a
  snapshot used on an encoder is held even if a later texture is rebound.
  The surface used as a mask then recreated at the same real VA obtains a
  view of the previous object before removal; subsequent target creation
  is separate, with the prior view pinned. No globally trusted lookup of
  old pixels. Existing feedback copy, exposure, mirror and shader images
  remain different paths. Swizzled derivatives are read-side only:
  Metal removes RenderTarget from their returned `usage`.
- `TextureUpgrade.h` and `SurfaceMap.h`: resolve actual parent and
  directly parented sample/mip/slice/swizzle (nested compositions fail closed), preflight the entire replacement and legal
  view; finish conflicting pass on the same queue before copying valid
  private 2D/2D-array mip/slice content. The caller checks the existing
  physical-index registration, content and mapping epoch around encoding;
  the producer updates preflighted owned slots without growing the map,
  invalidates derived resolves, and pins both generations/old views in
  the copy flight until real GPU completion even when publication fails.
  Recorded batches keep their own references. Existing device/resource
  alias barriers, guest CPU reads, DMA, query/labels and completion order
  remain in effect; no extra waiting on the hot draw path.
- Do not unify separate partial-range overlaps by guest VA or object shape.
  Never expand native texture types without validated size/layout. The
  GNM cube, 3D/BC assets, depth/stencil X32, integer transfer, buffer/IOSurface,
  GPU image write/atomic, client readback, VideoOut and display-ring
  capabilities retain the previous paths. In particular, preserve the
  1×1 shared exposure, VideoOut buffer transfer of exact integer bytes
  and stale-content protections. No NVN packaged textures, sparse map,
  zero initialization of unknown contents, or resolved-sample backfill.

## Validation boundary

A/B outputs are from a signed, same-binary replay with 720p default 2×,
no generated frames, inputs and code fixed where measurable. The exact
workload fixture is separate: both modes process the same 720p geometry,
attachment A/Bs, post-sample, and repeated clear/load-store expectations,
with per-sample and output equality checked before steady GPU timing.
Existing 1×/2× legacy color fixture and forced private-array upgrade checks
verify specific scenarios under Metal API Validation, not entire games.
Changed adjacent pictures are not a cross-run equality check. A display
drawable timestamp at 30 Hz is not proof of 60 Hz physical acceptance.

Local evidence folder: `$BASE/mac-full/nxnative-texture-usage-20261223/`.
The build and replay commands are `build-mac.zsh` and `replay.zsh`.
Retained per-run `before/after` records are observational environmental
notes, not proof about the cause of GPU or thermal drift.

### Controlled Metal workload on the Mini

The fixed workload uses the production `g3TextureUsageForSurface` decision.
The real Metal 4 Apple5 GPU exercised 1280×720 1× and 2×, primary/secondary
MRT, blended raster + repeated Load/Store, both linear/sRGB directions,
MSAA resolve, and read-only swizzle using one binary/one offline metallib.
Validation compared 3,686,400 raw words at 1× and 5,529,600 at 2× with no
differences. The 2× per-sample pre-resolve comparison included 692,633
pixels with unequal samples on each of the two attachments. The negative
control replacing Load with Clear changes the results. The swizzle view
has exactly its parent's usage minus RenderTarget; the root format/type,
private storage, parent/subresource and 1×/2× scope are inspected.

Eight warmups and 32 measured submissions per block, API Validation off
during the timing. Native GPU feedback block medians (milliseconds):

| Order | A1 / A2 | B1 / B2 (chronological B blocks) | B/A |
| --- | --- | --- | ---: |
| ABBA | 2.0547 / 2.0464 | 1.7120 / 1.7166 | 0.8360 |
| BAAB | 2.0464 / 2.0449 | 1.7007 / 1.7241 | 0.8371 |

This is about 16.3% less GPU time on the controlled workload; within-mode
drift was at most 0.41% (A) and 1.38% (B). This is not game FPS or direct
hardware bandwidth/compression telemetry. Hardware rationale:
[Apple texture optimization](https://developer.apple.com/documentation/metal/optimizing-texture-data)
and [Apple PixelFormatView](https://developer.apple.com/documentation/metal/mtltextureusage/pixelformatview).
Reproduce using `tests/test_mac_texture_usage_workload.py build/check/bench --require-production-policy --out NEW_LOCAL_DIR`;
raw fixture and signed-game evidence have separate checksums.

### Signed 2× game A/B: 152, 153, 155, 164

One app (`GOW3-Metal4-TextureUsage-20261224-000059.app`), play-test
SHA256 `884c4c89bbdc33818f7a1b345a87f9f8f51d406eeed139df65f44d47eadf17a0`.
Quiet windowed replay, full CUSA01740, 1280×720, original 2×, HUD off, no
GPU sample/tracing/API Validation, no frame generation. Each retained arm
has anchor 3101, exit 0, complete 660/660 changed adjacent VideoOuts, and
roughly 30 Hz confirmed drawable callbacks on the same observed current
display mode; the latter is not physical 60. Pilot 151 (other signed
source; 56.429/s) is not included. Connection interrupted 154 early and
156 did not reach game launch; their partial/attempt logs are retained
separately. The reverse B→A pair after reconnection used the same verified
app, and the isolated A control was still close to the first A.

| Replay | Mode | Pixel changes/s | Slowest 60/s | GPU ms/output | Draws/output |
| --- | --- | ---: | ---: | ---: | ---: |
| 152 | A | 55.967 | 47.751 | 16.335 | 1979.564 |
| 153 | B | 58.658 | 52.049 | 14.450 | 1908.227 |
| 155 | B | 58.592 | 55.057 | 14.585 | 1953.727 |
| 164 | A | 56.406 | 48.776 | 16.294 | 1940.318 |

Total different outputs / total time: **56.186→58.625/s (+4.34%)**.
Median GPU feedback across each two-arm mode: **16.315→14.518 ms
(−11.02%)**. B had about 1.48% fewer mean draws in aggregate. The first
direction has 1 and the reverse direction 2 of 11 aligned 60-output
windows close within 2% of both actual draw count and sum of PM4 words.
These restricted comparisons are ~1.88 ms and ~2.01 ms lower GPU time in
B respectively; words and draw counts do not attest identical guest
command contents, identities, camera or actual texture bindings. Logs
and pair-selection receipts are `quiet-ABBA.json` and `battle{152,153,155,164}`.
B actual lowest usage allocations are visible in counters; legacy has
zero such allocation and B has thousands, not an accidental stock fallback.
Together with controlled fixture proof this is good evidence of B GPU
benefit, not a claim stable 60 or delivered physical 60.

### Signed 2× game B/C: 165–168

Same signed SHA, scene anchor 3101, normal bounded termination, 660/660
real image differences per arm. C was selected explicitly, with no
fall-through, renderer error or unsupported-request rejection. Physical
display setting remains 30 Hz.

| Replay | Mode | Pixel changes/s | Slowest 60/s | GPU ms/output | Actual draws/output | Minimal allocations | Upgrades/copied bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 165 | B | 58.771 | 53.279 | 14.624 | 1923.782 | 7943 | 0 / 0 |
| 166 | C | 58.512 | 52.796 | 14.573 | 1893.691 | 7945 | 0 / 0 |
| 167 | C | 58.594 | 52.753 | 14.542 | 1913.136 | 7947 | 0 / 0 |
| 168 | B | 58.451 | 52.448 | 14.569 | 1933.818 | 7947 | 0 / 0 |

Combined **58.611 B / 58.553 C**, GPU 14.597/14.558 ms, while draw
counts also differ. No meaningful game benefit of the additional C
path beyond B was established. 0 real upgrades in both C replays is
the intended finding, not evidence that the transaction is unimplemented.
It is separately exercised by the forced private-array test. Keep C
off; B is the stronger reversible candidate, but the shipping default
remains legacy without sustained slow-window and physical-display
acceptance. Real 2× render 60 and physical 60 are **not** achieved in
this round.

### Independent 1× replay and environment controls

One game run per mode at 1×, same signed app, anchor 3101, 660/660
different outputs, normal stop, HUD/generation off, confirmed output
callbacks ~30 Hz. Do not combine these with the default 2× timings.

| Run | Mode | Pixel changes/s | Slowest 60/s | GPU ms/output | Real upgrades |
| --- | --- | ---: | ---: | ---: | ---: |
| 169 | A | 58.479 | 51.892 | 14.645 | 0 |
| 170 | B | 59.084 | 55.357 | 13.704 | 0 |
| 171 | C | 59.114 | 54.275 | 13.985 | 0 |

This direction is consistent with B saving GPU time at 1×; it is not a
balanced 1× significance result, stable 60 or evidence of C accelerating
beyond B. 1× compatibility views are not an alternative default adopted
to claim the frame-rate target.

Same-mode pre-battle drift, auditing raw PM4 word counts and equal pass,
draw and commit counts in the existing six prelude windows:
A152/A164 3 matched windows, GPU medians 1.760/1.710 ms; B153/B155
six 2.310/3.485 ms; B165/B168 five 1.610/1.640 ms; C166/C167 six
1.605/2.310 ms. None of these limited checks attest identical PM4 contents or
the reason for drift. Raw CPU/thermal/visible display info was kept before
and after each replay; no system state was altered. Treat remaining
scene/capture differences as conditions, not a standalone causal result.

### Production-source validation

The assembled Mac subset and new workload/parser checks ran **48 actual
tests, 48 passed** (`test-mac-final-verified.log`), including real native
Mac Metal API Validation, two sampling modes, the existing shader
binding/material/transfer/range/presentation/dual-gate controls and
publication without another submit. The individually compiled Mac
`Screen.m` and `MetalReplay.m` also passed the same-source iPhoneOS ARM64
SDK front-end check; there was no iPhone build or real device validation.

C's private 2D-array experiment verifies 2 distinct slices × 3 mips
plus a real held-GPU gate: seven failed setup/validation/encoding points
publish nothing, normal rename retains both generations through feedback.
After copying, overwrite only the new root and read it through a legal
R32Uint cross-layout view in the same encoder as the unchanged old root.
Both old and new actions produce the designed distinct byte patterns.
Nested swizzle ancestry is intentionally refused rather than guessed.
The real played title requested no view that used this storage migration.

The quiet app was built from source tip `0bc3228` before the optional
actual-pipeline diagnostic was added. The optional trace has its own
signed binary and cannot be used to augment quiet frame-rate samples.
When enabled its first sufficiently heavy 1280×720 2× BGRA color+depth
pass using the actual `g3_3ea8243dc299f63d_2` arms only the *next* eight
complete GNM jobs. Actual whole-encoder GPU intervals, attachment
roles/subresources/usage, real PSO-group sequence, normalized draw
parameters and bounded real binding-byte fingerprints are captured.
The trace does not copy GPU texture pixels and must report any
sampled-resource content it cannot match. Overflow, unmatched paths and
different command groups are rejected rather than treated as exact.

### Actual-PSO diagnostic closure (separate signed binary)

172 A and 173 B used signed diagnostic
`GOW3-Metal4-TextureUsage-Diagnostic-20261224-002122.app`, executable
SHA `1f2134bada83a83d19598c286a367f64dc47f6a18e983b0e5ff5d97a4930896f`
as recorded in `diagnostic.sha256`. Both actual-mode runs completed cleanly
at battle anchor 3101. The real heavy-pipeline trigger armed jobs
4252–4259 for A, 4242–4249 for B, captured respectively 24/25 color+depth
encoders and 532/503 ordered spans. The first c0 on each used the actual
1280×720 2× sRGB layout, load/store and root/view: A usage 21, B usage 5.

The relative job/encoder comparison overlapped 15 encoders, **0 exact**.
All 15 differed in ordered actual PSO/input summaries and did not attest
the GPU texture content; 11 also had bounded-byte omissions, and 7
differed in draw count/cut/segment. This is direct evidence of the intended
native allocation policy, not independent proof of equal game workload,
causal shader savings or hardware compression. A whole encoder interval
is never labeled the cost of a single shader. Evidence is
`diagnostic-passes.json`, `battle{172,173}/play.log` and both app hash files.

**Final decision**: B produced a reproducible fixed-workload GPU reduction
and improved same-binary 2× game A/B observations, but the slow segments
and actual physical 60-Hz acceptance did not pass. Keep B opt-in. C has an
independently verified conservative storage transaction, no real in-title
usage expansion in this scene and no benefit over B; keep C opt-in and
prefer the simpler B for the next full-quality validation. Production
default remains A. No experiment was merged, pushed or distributed.
