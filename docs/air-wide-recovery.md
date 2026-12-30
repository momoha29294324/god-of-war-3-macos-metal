# Air recovery, source only

This is the historical recovery record for base 5bb1f24 (Build 27).
See [current shared Play behavior](../packaging/ios/air-wide-recovery.md).

The original Mini-only commits and sealed 1560 AOT inputs were not present on Air; the
executable, game payload and graphics libraries are not part of this branch.
This branch reconstructs only the address/slot and first-packet evidence gate
as an offline CPU fixture, never as dispatch admission.

- Prior 18:9 Mini runtime proof was 1440×720, pitch 1536, with separate
  720×360 and dual-source receipts; these do not transfer to 19.5:9.
- Prior 19.5:9 Mini proved three real 1560×720 slots at pitch 1664, initial
  tile10 color-only rectangle, and one offscreen full overwrite under
  Load/Store sentinel. Not a game boot or follow-on half/depth/MSAA proof.
- Prior genuine AJM-init-only boot faulted without an attributable PC.
  Static caller points to a writable guest image global, not a stack.
  Subsequent exact lease build only linked on Mini; this branch doesn't
  claim it ran or reconstruct its privately pinned AOT inputs.
- Air has local full/compact/opening volumes and graphics, but these names
  do not establish equality with the Mini 1560 AOT or its shader pins.
  The original extended and local ambient-added images were not found in
  the Air inventory. On Mini the locally rebuilt candidate preserved 157
  digests and added only the exact original EXEC ambience file, accepted
  by B27's headless reader; never shipped or phone-verified. Keep any
  future exact candidate local, and require matching input identities.

## Exit ordering recovery

The Mini one-shot initially reached the exact rectangle but guest-side stop
could terminate it before the ordered host writer returned. The Air recovered
gate refuses late and duplicate packets, and has a bounded wait for an already
admitted writer only. Its native ARM64 fixture verifies stop-first, admitted
worker completion, duplicate rejection and timeout. No host producer or
dispatch wiring is enabled on Air without the exact 1560 profile/inputs.

## Air asset identity and stock fallback

Available stock/handoff shader containers have byte-equal original Mini
guest/display Metal libraries (b190249a… and f6841c43…). Whole-container
and custom AOT seal remain unavailable; do not use stock 1280 AOT as 1560.
The starter opening is 510,268,672 bytes, index 138a64d2…, with 57 logical
files, not the 939,102,843-byte Mini extension with 157 logical files.
Full backup contains the exact original EXEC ambient member (2,170,348
bytes, f8f1ebe779eea850ef5193e3180b85ceccff1cbb9d9b8f3e1064aebeaa909f8f).
The Mini 157-member manifest is absent. No new image or payload files.

Native Build 27 source-derived fixture verified four configurations:
1024×768 becomes 1024×576 with 96-pixel bars; 800×600 becomes 800×450 with
75-pixel bars; both selections preserve full UV. Geometry only, no device
or gameplay acceptance.

## Reconstructed exact 1560 boot on Air

The later source/backup audit recovered the stock 1280 boot and patch
identities, found the original file-backed aspect pair, and reproduced the
exact previous 1560 boot and patch SHA-256 (2bcf375d… and 612eaf68…).
The reversible local preflight then regenerated 37 private source units
for each size with the four verified translated camera instruction
boundaries. Both derivations used the existing ARM64 recompiler and
known local original CUSA01740, isolated on the external test volume. 1440 is a
newly-derived candidate (boot 07fc61b4…), not externally matched to the
old Mini boot without its earlier exact receipt. No generated file,
local asset, AOT object or game archive is in Git. No game/Metal execution.

### Real native registration links

With the unchanged, receipt-verified B27 runtime donor cohort, rebuilt
stock Submit/RenderDiagnostic and exclusive Bootstrap/memory/entry,
both recovered profiles link as ARM64, with 37 checked objects apiece.
1440 reuses 33 byte-identical-source O3 objects at the same compiler
flags and recompiles 4. 1560 link SHA e5ae5f01…; 1440 d0def9f5….
The binaries carry no renderer, UI or sound backend. They are ready
for diagnosis only and have no game-run or pixel result at this stage.

Both Air registration-only invocations subsequently passed once from
fresh external working directories (no renderer linked). 1560 reached
three 1664-pitch, 5,111,808-byte disjoint backing ranges in 1.267 s.
1440 reached three 1536-pitch, 4,718,592-byte ranges in 1.246 s.
Both returned 0, left the sealed inputs unchanged, and reported zero
draws, flips and texture allocations. This closes real boot/registration
only, not first-packet GPU correctness or later scene/render paths.

### Air Hor+ title source boundary, native 1680×720

* Exact signed host `86dc1adb…` ran for 76.198 s and exited at the
  witnessed stock title. Final shader pair `6d2dc8a4d84593a1/6d2dc8a47f6d9c23`:
  actual clip X/Y are ±1, UV covers all 1680×720, the target was zero before
  the ordered draw, and all 30 observed luma samples after it exactly match
  its input. At row 360 the input already has x197→198=21→8 and
  x1481→1482=10→19. Final scanout did not create the seam.
* Signed upstream host `17133a30…` exited at the same visually established
  title after 89.796 s, with 36 completed before/after observations. Actual
  offscreen root 2 / physical span 2 / mapping generation 318 had at least one
  seam before `4add57aa8b1a1fbc/4add57aa5eec8eb1` dual: row 360
  left x197→200=24→9, row 560=45→13. The pass changed those to
  21→21 and 43→44: it removed that left seam within this witnessed native
  root. The next half-size downsample and upsample use the same confirmed
  root 2 (reads/writes, respectively); the exposure sample had a different
  root 4, so extents are insufficient to join. The 768-record general
  budget filled before the final strip; this run cannot prove which root
  reached VideoOut. The offline successor gives final-spot observation its
  own fixed stock frame window, independent of general trace overflow.
* Candidate 256×256 R8 mask/atlas bindings existed
  with normal descriptor/actual extents; not evidence of a particular LOAD
  glyph, its vertex coverage, or a known menu focus. Stock controls were
  deliberately not sent past the witnessed title. These diagnostics are
  neither actual Gaia gameplay nor a shareable screenshot.
* **Reserved final/source run:** signed `b26f28a9…`, 62.931 s (ready
  3.562 s), exact final source is root 1 / span 1 / map 318 / writer fence
  8314, 9 final and 72 upstream rows, 10 matching segments. The left jump
  appears again during geometry batch 10, which begins with shader pair
  `ca760bed187ed1d6/ca760bed20411aae`. Across x197/200/1479/1482,
  y360 is (21,20,17,13) → (21,8,6,13), y560 is
  (38,38,13,6) → (38,10,4,6); the strip source and output agree at all 30
  observations. In the same texture, the earlier dual flattens the left
  jump; the 840×360 upsample leaves all eight tested positions unchanged.
  The geometry batch starts with three draws of 2154/2313/105 indices,
  then mixes other programs; later 6/12/18-index candidates immediately
  precede the first 6-index R8-texture group at sequence 234. All use a
  full native viewport and screen scissor. The three candidate R8 groups
  are actually drawn on this same texture/spatial generation (81/30/21),
  but no verified individual glyph ROI/quad or intended viewport mapping
  has been compared. Do not patch the batch's first program, assume the
  overlay ought to be full-width, or send menu input on this basis.

### Air native LOAD glyph experiment

* Ordinary 16:9 host `5bc9db78…` strict-signed same-byte executable,
  106.972 s from process launch (Ready 2.165 s). The rendered title really
  displays LOAD at approximately x149–209/y252–267 at 1280×720. All three
  atlas-signature candidates were encoded from seq207, far before the 768
  log cap; no candidate produced a completed ROI in this run (rc5).
  Existing fields cannot diagnose the rejection: guest format, viewport,
  slot, mask, PSO, and an atlas binding do not prove depth/query/feedback,
  primitive and instancing, physical native sample count, or copy completion.
* The opt-in probe observes only real pixels immediately before and after a
  candidate with native BGRA, single sample, color-only Load/Store, with no
  feedback/visibility/secondary/depth state. It emits only ROI metrics and a
  sparse red mark mask, not image data. Next offline variant adds a bounded
  exhaustive admission/copy receipt and actual vertex attribute selectors
  without relaxing any predicate. When depth/query is present, keep the
  normal pass and pursue actual attribute/constant/texture provenance.
* Hor+ matching host linked, not run during the shadow handoff. No title
  action beyond witnessed skip, no actual LOAD select/world PNG, no push.
* Guard-complete signed stock `d76c6b13…` saw the ordinary LOAD menu
  after credits naturally finished (no skip or menu input), 100.246 s,
  ready 2.680 s. All nine typed records, three each, proved the same
  blocker: DB control `0x700732`, current and previous depth attachments
  present. Stock depth is tested (bit 1), no depth write (bit 2 clear) and
  no stencil test (bit 0 clear) on these candidate draws. Their draw is
  non-strip, one instance, native single-sample BGRA, no second color,
  feedback, pending clear or visibility query. No copy commands were
  admitted. Seven actual vertex selectors repeat `22c,3ac,22c,22c,3ac,200,200`;
  selectors do not prove projective position/UV. The existing clip
  shader calculates XYZW from live fetch plus vertex buffers and uniforms,
  then applies the signed-direction viewport clip helper. Do not simply
  scale XY or disable depth. The direct inputs or real owner of the tested
  depth are the next comparison boundary.
* The natural-pass stock run `d553aa44…` reached real LOAD and stopped at
  125.605 s, ready 1.394 s. It admitted no completed ROI. It did read 63
  typed vertex-stream records (nine draws × seven actual GPU-bound streams):
  attr0 is a small local 2D quad, attr2 normalized, attr3 a small distinct
  atlas-window-like range. No CPU or GPU screen position was proved by that run.
* A subsequently linked offline pair adds the real clip transform/Metal
  viewport and a bounded reflection-driven witness for alias index 3,
  declared size table index 2, VS constant words 16–31 after the actual
  auxiliary offset. All three local selected-source VS variants reference
  that matrix. Pair 1 alone also supports a CPU projected bounds witness
  after read-only admission of six Float2 inputs and the actual matching
  post-model and projection coefficients; the witness declines skinning,
  mode 3, invalid/negative W, invalid inputs, or ambiguous/missing binding.
  This is not fragment visibility, alpha survival, or a proof of a whole LOAD
  string. No actual Hor+ menu was launched while shadow had the GPU.
* **Paired exact matrix run:** stock signed `99d48222…`, 105.545 s
  (ready 1.543 s), Hor+ signed `c960b337…`, 88.541 s (ready 1.719 s).
  In each true menu there are nine equivalent bound matrices. All 63
  typed input summaries, all 18 samplers and all nine draw guards match.
  Native projection x scale changes 0.0625 → 0.0476190485 reciprocally
  with half-width; both give about 40 screen pixels per model unit. The
  projection X offset gives about +200 expected screen pixels after the
  viewport change, while Y/Z/W and the clip helper agree. Six texture
  descriptors differ only for the separate half-size surface in pairs 1
  and 3, 640×360/pitch640 → 840×360/pitch896. Pair 2 does not bind that
  surface. The stock title had LOAD text; Hor+ did not.
* Both actual pair-1 traces had model flag 0 and mode 3; the then-linked
  CPU witness declined that mode, so those observations do not prove
  equivalent final model transforms, actual fragment survival, or a
  glyph placement failure. Later offline code accounts for the exact
  observed unskinned mode-3 XY input offsets from the selected shader
  (constant word 40 times ±0.10000000149 through FMA), includes the actual
  model transform/bias in its separate receipt, and passes three positive
  and four negative CPU cases. No subsequent game run or fix is implied.
* **Placement resolved:** stock signed `939aa2b1…` (133.849 s,
  ready 1.868 s) and Hor+ signed `57d11110…` (85.284 s, ready
  1.705 s) both reached the actual title. Three calculated bounding
  boxes based on the actual validated GPU inputs match the visible stock
  LOAD row and the equivalent Hor+ row. Their left positions are
  149.595/164.780/179.298 vs 349.595/364.781/379.299; left and right
  bounds shift 200 px within 0.001 px and vertical bounds all agree.
  The model coefficients and bias 42.8125/53.515625/53.515625 are
  identical. The Hor+ title text remains absent: evidence rejects the
  wrong-layout explanation for these draws; it does not identify
  the cause of lost fragments or unlock any blind Load path.
* Offline follow-up uses Metal 4's native visibility result API on the
  three same projected LOAD quads. Its result buffer is distinct from
  guest queries, reset once per existing selected pass, no new pass
  boundary or depth/alpha overrides, and a result is read only after the
  stock GPU completion. A count differentiates sample survival, not
  actual color/alpha or later overwrite. Linked offline only.
* **Visibility resolved:** both real menus completed all three original
  LOAD counting operations and returned exactly 342 / 272 / 255 passing
  samples, stock 105.430 s and Hor+ 90.070 s, ready 12.593/15.983 s.
  The wide title still does not display its labels. No position or
  whole-draw depth/stencil change is warranted by this evidence;
  geometric sample survival says nothing about actual RGB.
* Next offline witness reads actual single-level R8 binding slot 1 from
  the three verified fragment invocations, at the admitted projected
  quads' attr3 UV bounding boxes (the VS exports it in locn8.zw),
  padded by one texel. It reports regional mask min/max/nonzero/hash
  with no dump or reconstructed mask. It independently observes
  actual BGRA before/after the same natural target pass at x148 vs
  x348; no added pass split and no claims about individual PS alpha
  or how far the sealed PS modifies incoming UV until verified.
  Three atlas records and stock visibility witness with the same
  frame/width are required before reporting a complete observation.
* After asset relocation, the new shader path under the project
  _build independently matched the original SHA256 558866e1….
  New builds, signer copies, logs, sessions and TMPDIR remain in that
  project _build; the live baseline evidence directories stay intact.
