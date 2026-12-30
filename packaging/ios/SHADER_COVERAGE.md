# CUSA01740 offline shader coverage

Run these checks on the Mac with Xcode's iPhoneOS Metal tools. Keep the
inventory, manifests and reports in a private build directory. No input
requires a phone, a playthrough, an installed PSO cache or a capture of a
particular failure. The input is an already extracted local game.

## Reproduce

Set `GAME` to the full dump root containing `eboot.bin`, `EXEC` and `sce_sys`.
Use the paths in [PLAY.md](PLAY.md) for `OUT`, `IN` and `TN`. For a test suffix,
replace `IPA` with the actual unsigned filename. Generate the first two files
before compiling. Do not rebuild them from a compiler work directory.

```sh
mkdir -p "$OUT"
python3.12 -B packaging/ios/shader_inventory.py \
  --game "$GAME" --output "$OUT/inventory.json"
python3.12 -B packaging/ios/shader_requirements.py \
  --inventory "$OUT/inventory.json" --eboot "$GAME/eboot.bin" \
  --output "$OUT/required.json"

# Build the unsigned play app as described in PLAY.md.
IPA="$OUT/iOS-Play/GOW3-CUSA01740.ipa"
python3.12 -B packaging/ios/shader_coverage.py \
  --requirements "$OUT/required.json" --ipa "$IPA" \
  --shaders "$OUT/iOS-Play/shaders.img" --touchnx "$TN" --deps "$DEPS" \
  --output "$OUT/coverage.json"
```

The first two commands write evidence even when it has known gaps. Only
the final command returns a coverage decision. A nonzero exit blocks
signing. A structurally invalid input may fail before a JSON report exists.
The play signer runs full shader coverage before `codesign`, using private
copies of the unsigned archive, shader image, and independent requirements.
Before publishing the final file it always verifies the real signature,
provision and entitlements, target, ZIP members and CRCs, profile and Pair
bytes, and executable selectors/compute ABI. It rechecks the full image
digest against the audited image and signed Pair, not just its index or
mtime. If every executable byte outside the precisely checked append-only
Mach-O signature changes is identical, that same transaction can reuse
the deep coverage result. An unsupported signing layout runs full coverage
again and compares the resulting identity; a known payload change fails.
No on-disk coverage report is reused by another run. The report sits beside
the unsigned archive. The separate `--check-release` mode still checks
distribution metadata only.

An alternative inventory input is `--rom "$ROM" --touchnx "$TN"` for a full,
uncompressed DMROMFS1 volume. This is useful for comparing WAD offsets and
content hashes. The prepared game volume excludes the executable and other
files. An image-only inventory cannot clear the release gate. Scan the
source dump for the complete input. Compressed ROM blocks must be checked
against their uncompressed sources.

## How to read a failure

1. Look up the 16-digit ID in `required.json` under `programs`. The record keeps
   every site, package name, stage, code and linked header hashes, usage
   slots and required descriptor addresses. Each file in `files` has its
   own hash, scope, parsing gaps and, where present, the linked technique
   entries. Preserve the fallback permutation and all material references.
   Identical code with different IDs still needs a route for each ID.
2. Read `coverage.json` under `issues`. A missing catalog row, missing
   program, absent first layout, absent export, incompatible stage and
   incorrect binding have separate reasons. An ID in `ids_with_artifacts`
   contributes to a count of IDs with some output. That count includes
   partial or unusable outputs.
3. Follow `variants[id][suffix]` to the selected bank, target name and layout.
   `functions[bank][target]` contains the final AIR stage, texture shapes,
   samplers and buffer slots. The paired `shaders.img` contains the guest
   and display libraries plus `graphics/native.plist` with the supplement,
   variants, layouts, fetches and compiler receipt. The audit rejects the
   old Mach-O `__g3metal` section and loose IPA shader files. It uses
   iPhoneOS `metal-opt` on each bounded AIR
   module, checks the actual function table and module digest and matches
   entry metadata to the exported name and stage. It never loads a macOS
   library as a proxy for iOS.
4. Check `duplicate_inputs` for shadowed inputs. Precedence is unchanged.
   A shadowed input can be accounted for at another suffix of the same ID
   and stage only when the source, layout and fetch digests all match a
   selected entry there. An unexplained difference blocks signing.
5. Read `runtime_checks` separately from `issues`. A verified static package
   can still encounter new values of descriptors, vertex attributes, buffer
   formats or texture views. Counts overlap. Each entry identifies an ID or
   an inactive recipe. An unknown format, unresolved input, missing program,
   unverified candidate, bad export, wrong active binding or missing runtime
   route remains a failure. A linked compiler alone cannot satisfy the audit.

## Match an external shader package

The builder uses TouchNX DMROMFS1 packing. It computes the human-readable
`seed_fingerprint` from sorted graphics-relative names, a NUL and each
file's raw SHA-256 digest. GOW3 uses paths relative to `graphics/` for
nested catalogs and has no separate warm-up lists. The stamp itself,
GPU pipeline archives and transport manifests are excluded. The full
lowercase hex fingerprint and a newline are stored in
`graphics/fingerprint.txt`. A separate `shader_id` follows TouchNX's
canonical compatibility and file inventory identity. The release's
`Pair.plist` binds both values, the complete image SHA-256, the supplement
digest and the existing index and resource hashes. Compare the full digests
for acceptance. Recompute them from the delivered image before signing.
The six-character launcher label alone cannot establish compatibility.

## Compiler resource order

Run the coverage command above with
`--binding-cache "$GOW3_IOS_BINDING_CACHE"` to independently read every
base compiler input, including exports shadowed by the supplement. Use the
original base compiler directory. The optional check compares each SPIR-V
hash and stage, re-extracts the ordered resource map and vertex fetch, and
compares them with the app's signed map. A swap between identical texture
types fails this check even when the Metal argument signature is unchanged.
Supplement inputs use their existing compiler receipts, alias targets and
AIR argument bounds. Compute uses its dispatch-specific verification.

The renderer reads the compact map for the selected function and obtains
fresh descriptor values on each draw. Each resource kind has its own order.
An image's binding number cannot determine its sampler number. The immutable
image route exclusions apply before the app overlay. A guest record cannot
replace a supplement or clip function's map. GSR2 snapshots are retained to
reconstruct those exclusions and verify the original specialization. An
absent source map selects GCN resolution with the current program and state.
The runtime never reconstructs locations from neutral descriptor contents.

## Limits of a static result

The scanner reuses the bounded OrbShdr v7 and WAD parsers in
`packaging/macos/native`. It searches every regular file at byte granularity,
including files outside the usual WAD path. The signed-relative technique
vectors and linked header checks follow OlympusPort `contrato.cpp` at
`e172f79`. WAD material permutation numbers and GNM usage slots are kept
separate from Metal function suffixes and argument indices. The regional
executable digest must match the supported CUSA01740 profile before the
49 texture semantics are read. No per-gameplay shader ID is an input rule.

For direct image descriptors, join the technique slot to the semantic
dimension and GNM register. Follow its inline or extended descriptor
address through the effective G3L2 or G3P2 layout to the actual AIR
argument. Buffer aliases follow `BindingPlan.h`. The indexed path starts
at recipe zero, prefers an available vertex clip function and respects the
fragment alias and its library. A nonzero fragment candidate with compatible
dimensions is not a proof of selection. Several candidates can have matching
types. The diagnostic opening override is outside the normal selection proof.

The scanner records every candidate, including potentially unused code.
DLC and bonus files have separate scope markers. Unsupported formats,
unresolved nested payloads and incomplete source coverage block signing.
The system metadata allowlist covers files excluded from app0. These still
receive a raw program scan. The scanner bounds debug companion vectors by
their embedded count and size. For executable programs the ELF segment
mapping, group rows, header offsets, usage table, code and stage must agree
with the independent raw scan. Non-indexed routes require separate evidence. The receipt
binds the actual selected SPIR-V inputs and ABI data to the supplement.
It cannot establish correctness of the original GCN-to-SPIR-V translation.
No PSO combination enumeration is performed. Keep the terminal copy/export
error panel active for unproven draws.

## Tests

```sh
GOW3_TOUCHNX="$TN" python3.12 -B -m unittest discover -s tests -p 'test_ios_*.py'
```

The synthetic package test invokes the Apple toolchain, builds a tiny
arm64 iOS binary and checks a real paired image. Its dummy main has no
game renderer, so that test substitutes the game-specific symbol check.
The real IPA check retains the guard. The negative test removes an input,
its declaration, layout and linked function, then regenerates the catalog,
payload and pairing hashes. The unchanged independent requirement must
still fail. A separate two-variant test keeps both functions present and
checks a wrong 2D versus 2D-array selection with two different shader IDs.

## Historical CUSA01740 check on 2026-12-24

Tested the supported regional executable, reported version 01.00, on a Mac
using the unsigned iPhoneOS play build based on `31388ea` with the compiler
receipt enabled. This build used the ordinary play profile, bundle build 8,
with the coverage-audit suffix. Neither the historical Build 14 IPA nor a
matching device session was available. All counts below describe this
particular source dump and package.

| Evidence | Result |
| --- | --- |
| Dump files scanned | 3,932 including 65 optional paths |
| Shared with the full local ROM | 3,892 files with matching content hashes |
| Bounded OrbShdr occurrences | 136,241 |
| Distinct IDs | 97,567 including 23 embedded in the executable |
| Distinct stage and code pairs | 27,960 |
| Guest, supplement and display exports | 1,363 / 386 / 3 |
| IDs with any artifacts | 904 |
| IDs without a corresponding entry | 96,663 |
| Unresolved input conflicts | 2 |
| Layouts rejected under indexed decoding | 9 |
| First selections with static type disagreements | 10 |

**Signing was blocked.** The missing list contains 48,331 vertex, 48,329
fragment and three compute IDs. Of those, 29,062 have a represented twin
with matching code, header and input digest, eight share only the stage and
code, and 67,593 have no code twin in the represented set. The report keeps
these lists under `families.missing_by_family`. None of these matches
automatically authorizes an alias. The number of reachable programs and
the set of all required views remain unproven.

All WAD IDs have linked stage header information in this scan. Gaps include
23 opaque files, 14 unresolved debug companion records in one WAD and the
23 executable programs without linked WAD headers. The report lists each
affected program and resource. A type disagreement can require inspection
of an intermediate view. It is not by itself a reproduction of a device fault.

The historical vertex ID `a5a3c083f47d0810` is present in the original WAD
and asset index, absent in the guest bank, and present with the original
and clip exports, layout and fetch record in the historical build's supplement. Its
paired fragment resolves through a guest alias. The old missing-program
report covered the runtime index and canonical library names. Without the
historical artifacts we cannot attribute the old omission to a specific
build step. For the earlier texture regression, the static 2D requirement
conflicts with the guest function ending in `_0` at AIR slot 3. Both `_1`
and `_2` have a 2D declaration at that slot. The current package routes
the default through `_2`. Neither ID controls the scanner or its decisions.

## Compile the statically provable subset

Use the same versioned requirements and a fresh, private output directory.
The host tools need CMake and Ninja. Build the two pinned dependencies for
each SDK as in [PLAY.md](PLAY.md).

```sh
python3.12 -B packaging/ios/play_deps.py --deps "$DEPS" --host --jobs 4
python3.12 -B packaging/ios/complete_shaders.py \
  --requirements "$OUT/required.json" --baseline "$OUT/coverage.json" \
  --game "$GAME" --eboot "$GAME/eboot.bin" \
  --ps4-root "$DEPS/ps4-native-mac" --gcn-build "$DEPS/shaders-macosx/gcn" \
  --out "$OUT/static" --jobs 4
```

For the full image replace `--game "$GAME"` with
`--rom "$ROM" --touchnx "$TN"`. Keep the original executable. The optional
`--baseline` subtracts IDs with entries in a matching product audit. Run
without it to reconsider existing IDs. For focused checks use `--ids FILE`
with one ID per line or `--only ID`. A subset run covers only its selection.

The batch rechecks the executable, file hashes, linked declarations, ABI,
code and input tables. It uses the upstream GCN compiler for supported
fetch and fragment contracts. Each SPIR-V file pairs with a `.g3l` containing
the SPIR-V SHA-256 and binary layout. A vertex `.g3v` contains both SPIR-V
and layout SHA-256 values followed by the G3V1 fetch contract. A mismatched
pair or a conflicting existing output fails.

Read `$OUT/static/report.json`. Only `batch-complete` exits zero. A
`partial` batch supplies its successes and identifies every unresolved
selection. `blocked` and `error` require investigation. To try the verified
outputs, prepend the directory to the existing cache list, rebuild Play
and rerun the independent package audit.

```sh
export GOW3_IOS_SHADER_CACHE="$OUT/static${GOW3_IOS_SHADER_CACHE:+:$GOW3_IOS_SHADER_CACHE}"
```

## Precompile the linked WAD programs

Start from the independent `required.json` above and the pinned dependencies
from `play_deps.py --host`. Use a local build directory with several GiB
free. `COMBINED` is a Play image that already contains the guest, display
and supplement libraries. Keep its original copy for older app builds.

```sh
python3.12 -B packaging/ios/prebake_shaders.py \
  --requirements "$OUT/required.json" --game "$GAME" --eboot "$GAME/eboot.bin" \
  --deps "$DEPS" --out "$OUT/prebake" --jobs 6
python3.12 -B packaging/ios/prebake_embedded.py \
  --requirements "$OUT/required.json" --eboot "$GAME/eboot.bin" \
  --deps "$DEPS" --out "$OUT/graphics" --jobs 4
python3.12 -B packaging/ios/prebake_compute.py \
  --requirements "$OUT/required.json" --eboot "$GAME/eboot.bin" \
  --deps "$DEPS" --out "$OUT/compute"
mkdir -p "$OUT/merged"
python3.12 -B packaging/ios/merge_prebakes.py \
  --requirements "$OUT/required.json" --bank "$OUT/prebake/prebake.bin" \
  --bank "$OUT/graphics/embedded.bin" --bank "$OUT/compute/compute.bin" \
  --output "$OUT/merged/prebake.bin"
python3.12 -B packaging/ios/shader_image.py --touchnx "$TN" \
  --image "$COMBINED" --prebake "$OUT/merged/prebake.bin" \
  --requirements "$OUT/required.json" \
  --out "$OUT/guarded/shaders.img"
python3.12 -B packaging/ios/part.py --input "$IN" --root "$OUT" \
  --app "$APP" --touchnx "$TN" --play "$DEPS" --host --jobs 3 \
  --shaders "$OUT/guarded/shaders.img" --frames 1200
```

Alternatively replace `--game "$GAME"` with `--rom "$ROM" --touchnx "$TN"`
for the verified full uncompressed volume. Keep the original executable.
For small probes use `--stage vertex` or `--stage fragment` and `--limit N`
specialization groups. Keep probe products separate from the full batch.
For a base image without the supplement, also pass `--native` to
`shader_image.py` as shown in [PLAY.md](PLAY.md). Rerun the product audit
above on the actual paired archive and external image.

The builder follows nxnative's split between the original program map,
translation cache and target Metal content cache. Each source file is
checked against the requirements before following its WAD links. A group
requires equal stage, code, resource declarations, input digest and
stage-specific headers and semantics. Every logical ID keeps its own route.
The builder keeps distinct linked declarations for one program. It uses
the executable's format table, full and rigid vertex inputs, additional
slot sets from same-WAD mesh/material links and ordinary or sRGB color
targets where the pixel header declares color. These are bounded candidates.
No save data, draw trace or PSO list selects them.

GNM resource tables and flat sampler tables have disjoint bounded storage.
The `0x15` usage is the flat sampler pointer in the
[fpPS4 shader definitions](https://github.com/red-prig/fpPS4/blob/trunk/chip/ps4_shader.pas).
Compiler reflection, live descriptor storage, the argument tables and
the binding cache support 16 textures and 16 samplers per stage. The
buffer and vertex attribute limits remain 12. Legacy layout formats keep
their original limits. Unsupported layouts still require a valid first-use
path for the draw.

The GCN compiler serializes the resource plan and specialization. The host
restores it with the same GCN build identifier as the device, checks its
owner, stage and length, and uses the Play MSL generator. Metal 4 compilation
targets iPhoneOS. Translation inputs and final MSL/toolchain identity have
separate on-disk caches. The seekable `graphics/prebake.bin` index records
the requirements digest, program routes, code hashes and individually
hashed GCN and Metal payloads. Identical Metal libraries share a range.
The external image fingerprint includes this index and all its payloads.
No game shader files belong in the IPA or in Git.

`prebake.json` records attempted groups, modes, per-stage ID counts,
unresolved IDs, partial modes and mesh parsing errors. A successful command
can produce a **partial** bank. Zero usable candidates is an error. The
separate signing gate inspects the final image, checks the linked loader,
compares aliases to the independent requirements and reflects each distinct
iPhoneOS AIR library. The audit then reads the image again through the C++
loader, deserializes each GCN object with the pinned compiler and compares
its owner, stage, length, routes, resource classes and compute threadgroup
dimensions with the independent inventory and real AIR. A missing compiler
dependency or an unrelated serialization blocks signing.

For single-sample fragment specializations, a guest MSAA texel read can
leave a declared sampler unused. The host checker uses the pinned SPIRV-Cross
core to match each separate sampler in descriptor set zero to its GCN
binding and Metal slot. An absent AIR sampler counts under
`counts.sampler_inactive_in_spirv` only if that exact variable is inactive
in the sole fragment entry point. A missing active sampler, an ambiguous
binding or an undeclared sampler blocks signing.

To reuse an older WAD bank with newly recovered executable headers, pass
`--previous-requirements` to the merger. It requires matching game version,
executable, file sizes and hashes, technique records, ID sets and WAD ABIs.
Only detached executable header information can be added. Preserve the
original input banks and manifests for reproducibility.

### Add combat materials to an older bank

A full batch already enumerates the known combat sampler variants. If a
verified older bank has only the ordinary unorm and sRGB candidates, use
`--combat-fragment` once per missing program. This example targets the
material observed in the [720p battle](../../docs/metal4-battle-ab.md#combat-s2-m2-20261230).
Use the original requirements and matching executable, and a separate
output directory. `BASE_BANK` is the original combined `prebake.bin`.

```sh
python3.12 -B packaging/ios/prebake_shaders.py \
  --requirements "$OUT/required.json" --game "$GAME" --eboot "$GAME/eboot.bin" \
  --deps "$DEPS" --out "$OUT/combat" --combat-fragment 15734c2a1f9c9782
python3.12 -B packaging/ios/merge_prebakes.py \
  --requirements "$OUT/required.json" --bank "$BASE_BANK" \
  --bank "$OUT/combat/prebake.bin" --output "$OUT/expanded/prebake.bin"
```

Each requested ID needs a verified linked technique and a recognized
sampler layout. The tool emits only the combat sRGB candidates. A missing
program, unrecognized pair or failed translation prevents publication of
the overlay. The merger rejects repeated specializations. Repack with
`shader_image.py` as above using the expanded bank, rebuild the matching
pair and collect pipeline descriptors for that exact image. Rerun the
coverage checks before signing. At 1×, materials that read a guest MSAA
texture can still require runtime adaptation. Check the registered Metal
library and pipeline instead of relying solely on first-use log counts.

## What the signing decision covers

`shader_coverage.py` runs the same checks for the product audit and both
signing passes. Its `pass` is scoped to the static package and linked routes.
`shader_dispatch.py` moves only specific, supported runtime values to
`runtime_checks` once their offline candidates and consuming paths are
verified. Unknown usage kinds, unverified source addresses, unexpected
compiler omissions and missing independent evidence still block signing.
No device-specific override exists.

* For compact fragment layouts, a resource-table reference must match the
  declared pointer register and an eight-word aligned offset. Every linked
  technique must agree on the slot semantic. Flattened GSR2 offsets cannot
  establish the original pointer. For these cases the image redirects the
  indexed draw to the GCN descriptor walker. An incompatible legacy recipe
  stays visible in `inactive_recipes`. The app removes it before indexing.
  The verifier independently reconstructs the entire plan and the embedded
  non-indexed pairs from source headers and actual AIR.
* For executable programs without material metadata, direct inline and
  extended descriptor addresses come from usage records. Active view types
  are checked at bind time. No shape is inferred solely from an AIR type.
* The six compute adapters are read from the actual `__TEXT,__g3csabi`
  table used by the PM4 dispatcher. Three fixed adapters require compatible
  headers, thread counts and exact AIR resources with matching access modes,
  including the texture-free transfer variant. Three more use offline GCN
  objects and Metal 4 libraries. Dispatch checks the program bytes, state
  and descriptor ranges. Overlapping buffer aliases share storage. Writeback
  requires the same mapping generation under the backing memory lock.
  Unsupported work stops with a diagnostic.

### Guest buffer 0 field layout

The resource audit checks how functions reach their buffers. Its
`mismatches` loop for guest descriptors skips buffer 0, which the host
fills itself. A valid binding and sufficient capacity can still put a
value in the wrong member. In the [Gaia shadow incident](../../docs/ios-shadow-stencil-opval-20261226.md),
both scene dimensions fit in the allocation at words 29/30 while the
compiled shader read words 31/32.

The [shared field table](../../gpu/shadps4/shader_recompiler/aux_layout.h)
drives the scene emitter and the CPU offset assertions in [GuestAux.h](GuestAux.h).
[The binding tests](../../tests/mac_binding.m) inspect bytes produced by the real binder.
[The AIR reader](aux_layout.py) compares names, offsets, types, strides, lengths,
alignment and size against both the scene and GCN definitions. A missing member
table or a mismatched field fails the audit. Compute functions can have ordinary
parameters in slot 0, so the reader distinguishes those from GCN push data.

The signed `Pair.plist` contains `aux_layouts` with a version, content digests
and a layout ID per library, stage and function. Rebuild the application to
regenerate this table from an existing matching graphics image. The package
audit independently rebuilds it and rejects stale or missing entries.
The host resolves aliases and variants before caching the selected layout
in the pipeline plan. GCN specializations from the precompiled bank,
device cache or a new translation share the [Metal 4 type check](AuxBinding.h).
It runs once per new plan or compute specialization. An absent catalog
entry is an error, while ID zero explicitly records a function without AuxData.
See [Issue #1](https://github.com/devinhurry/gow3-macos-arm64/issues/1),
the [implementation notes](../../docs/metal4-aux-layout.md)
and the [Mac regression](../../docs/metal4-aux-regression-20261226.md).

## First use on the Metal 4 worker

`Geometry.inc` first looks for a suitable offline recipe. On missing or
unusable vertex/fragment layouts, an incompatible vertex fetch or a
missing required clip conversion, it can compile the current stage before
encoding the draw. It can also retry a mismatched fragment texture shape.
After a successful retry, the same program gets a cache probe before the
offline bind. Only matching code and compatible specialization can hit. A
miss leaves normal offline selection in place for the current draw.
No playthrough, per-program exception list or recording is needed for the
live translation.

Before translating a new indexed specialization the worker searches the
precompiled routes by ID. It reads only the matching records from the
verified image descriptor, checks stage, length, original code and payload
digests, restores the GCN object and calls `gcn_shader_is_compatible` on
the current state. An incompatible candidate leaves the next candidate
and the normal first-use compiler available. If Metal rejects the paired
library, the restored resource plan can regenerate the MSL for the same
draw. No runtime data is written back to the image.

`LiveShader.cpp` adapts the register decode, `GetShader`, `BindResources`
and `MakePushData` from ps4-native-mac `40062a1`. The current PM4 registers
locate the GCN code. The header, stage, length and ID must match. The
adapter uses the original GCN compiler and SPIRV-Cross, then
`MTL4Compiler` compiles MSL 4.0. Guest CPU code stays AOT. A per-screen
512-entry LRU checks the program bytes and
`gcn_shader_is_compatible` before reuse. Descriptor values are refreshed
on each draw. A Metal library shares its GCN entry's LRU slot. The token
changes on every replacement to keep pipeline identities distinct. A
new specialization after eviction or restart can still stall a frame.
The PSO disk policy is unchanged.

The compiler covers the indexed geometry path. Separate fullscreen or
compute handlers, unmapped inputs, unsupported fetch patterns and
resource classes still need explicit support. A translation or Metal
compiler error is reported with stage and ID. No placeholder or skipped
draw is substituted. The audit records `product.indexed_first_use_linked`
separately from the offline coverage counts. A linked translator cannot
prove that every future descriptor or dispatch is supported.

## Build 18 recheck

Two independent runs on the full CUSA01740 image reproduced the same
25 vertex and one fragment output sets. All 26 resolve in the new unsigned
iPhone package with their layouts. The audit found 930 IDs with some
artifacts and 1,363 guest, 438 supplement and three display exports. The
96,637 IDs without offline entries include 48,306 vertex, 48,328 fragment
and three compute candidates. Reachability is unknown. The ten binding
disagreements, nine invalid layouts, two conflicting inputs and unresolved
source domains still block strict signing. The historical vertex ID is
present with its clip variant. Device behavior remains unverified.

## Build 20 reference package

Build 19 was already in use by an earlier provisional package. Use build
20 for this image and verify the fingerprint before starting the game.

The full local 01.00 dump yielded 97,567 IDs in 3,932 files. All of those
IDs have an offline artifact in the paired package with fingerprint
`2c5209`. There are 48,780 vertex IDs, 48,781 fragment IDs and six compute
IDs. 23 IDs came from the executable. The embedded graphics builder made
71 conditional records for 17 IDs. The compute builder supplied the three
missing entries. The remaining three use fixed adapters. The graphics bank
and compute additions share the external image with the original libraries.

Of 185 initial image-source warnings, 55 matched compact table references
and two matched inline or extended addresses from executable headers. 107
flattened templates and 21 cube-to-array cases now use checked resource
walkers. Together with ten previous disagreements and nine oversized
templates, the runtime routing plan retires 147 indexed recipes. All
original receipts remain inspectable. Six embedded draw pairs have an
explicit geometry route. `a5a3c083f47d0810` was found in `R_UI.WAD`
and routes to the exported vertex clip variant.

The ordinary Apple Silicon replay with this package completed a 720-frame
first-battle measurement with 720 pixel changes, zero generated frames,
38 combat inputs and 54.34 new draws per second. The anchor differs from
earlier runs. This is a functional sample on Mac. Other gameplay,
specializations and iPhone execution still require device testing.

## Reuse of Metal reflection

Ordinary Play builds and signing share a private authenticated cache under
`~/Library/Caches/gow3-ios-air`. Only Metal resource layouts are cached.
The keys include the actual library bytes (ordered full digests for the
prebake set), bank, Apple disassembler, Xcode version, Python interpreter
version, reader code and AUX contract. A changed bank or tool requires
fresh reflection for that bank. The signing log reports each bank and
elapsed time. Keep the directory private to this Mac and account. A
damaged record aborts the build. Delete the cache directory to rebuild it.

Every ordinary signature still checks the current IPA and loader revision,
independent requirements, full image digest, all GCN payloads and routes,
layout compatibility, executable and signed archive. The signed loader
manifest must identify the same game revision as the shader requirements.
`sign_play.py --fresh-air` and `--record-coverage` force fresh disassembly.
Standalone `shader_coverage.py` also runs without the cache. The separate
incremental signing mode below still requires its own enrolled proof.

## Explicit five-second incremental verifier

Incremental signing is opt-in. Do not copy a coverage JSON from another
release, copy a local key, or trust a previous image filename, size or mtime.
Use an account-private directory (0700), outside Git, on this Mac. The local
authority is dedicated to verification; it is not an Apple signing key.

1. To enroll an existing ordinary local Play link into the cache, sign it
   using the regular command with `--record-coverage --coverage-store CACHE`.
   That run performs full coverage and the normal signature/entitlement checks
   and puts the authenticated proof only in the private cache.
2. Future eligible signing commands use `--incremental --coverage-store CACHE`.
   The full image and independent requirements SHA-256, the audited Pair and
   AOT payload, verifier/toolchain identity and linked routes must agree. The
   verifier reads each IPA's ZIP members once with CRC, checks the exact linked
   executables, and verifies Apple's actual signed output and the expected
   provisioning bytes/entitlements. A miss or a verification time over 5.0 s
   stops before placing the signed release file. No silent time-budget fallback.
3. To allow qualified non-rendering TouchPad changes across fresh links, first
   initialize the private cache with
   `sign_play.py --init-coverage-store CACHE`. Set
   `G3_INCREMENTAL_COVERAGE_STORE=CACHE` when using the normal paired
   iPhoneOS Play builder. Its local authenticated receipt binds the actual
   linked executable to the ordered exact content of the renderer, native and
   AOT objects and libraries; only the separately compiled TouchPad object
   may differ. The first link of such a cohort still needs the full audit in
   step 1. Without that build receipt the proof requires the prior executable
   bytes exactly. Build-number-only changes remain eligible. A marketing
   version change, general App, shader, renderer, toolchain or paired
   immutable data change requires a new proof.

The proof key and proof files stay local; neither is put in an IPA, Git, or
published. A copied proof grants no authority in another private store. The
private cache and checks run as the same locally trusted account as the
release tools. They protect against stale/untrusted archive and receipt data,
not arbitrary code executing with those same account permissions. Use the
release toolchain and checkout without changing them during signing. The
incremental entry point reports the matched proof rather than reissuing
a deep-coverage JSON from an earlier build. Release automation should use
the successful incremental signer exit; do not mistake a preexisting JSON
report for a new release receipt. Signing time, ZIP creation and uploads are
not part of the verification clock.

### Bundled PSO-only updates

Migrating an existing release to the signed bundled PSO layout requires a new
**full** coverage enrollment with the exact new primary shader pack. The app may
continue to mount the explicitly paired legacy image, but the incremental signer
still checks the full SHA-256 of the canonical primary image, not its short
graphics label. A shader, Pair metadata other than the checked seed descriptor,
requirements, AOT profile, verifier, or non-UI object change still requires a
new full proof.

After enrollment, the only PSO-specific audit-key projection is
`Game/pso_manifest.tsv` and its independently verified `bundled_pso` descriptor
in the otherwise canonical binary Pair. Every new table is bounded by the
runtime size and row limits, independently checked against the exact Pair
digest and shader ID, and each descriptor function and stage must be in the
locally authenticated full audit of the paired device Metal libraries. The v2
projection includes the SHA-256 and reflected stage of each immutable prebaked
library alongside guest and supplement exports. Re-enroll with a full audit
when moving from v1. A proof without those tables cannot authorize a PSO-only update. The audit
key still pins all other Pair fields and fixed members, the actual executable or
eligible verified object cohort, and all other audit inputs. It never accepts a
previous release's raw PSO hash in place of the new one.

Within each signing transaction, both the actual current TSV and actual Pair
hash are retained, CRC checked, and compared unchanged between unsigned and
signed archives; Apple signature/profile/entitlement and the 5.0 s verification
deadline are unchanged. A scope miss or time overrun does not publish an IPA.
