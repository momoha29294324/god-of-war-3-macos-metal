# GOW3 iOS true internal profile (not a supported release setting)

Prototype adapts existing authored full/half guest raster operands using the
same substitution as the desktop profile builder. This affects guest-native
VideoOut and its own UI, not the final iOS drawable. The 960x540 variant has
five width and seven height operands and a half-size data pair (480x270),
retains the known 720p arena, and leaves the 60 engine and 7104 MiB DMEM intact.
Both intro writes are retained. The source executable and modules must
match the authorized local release. No protected bytes are distributed.

Mini: 17 file-backed signature writes, checked bounds, no relocation or
overlap, and byte-identical 720p reconstruction. Same 37 generated AOT units,
four differed after the same vector/no-poll transformations. No derived
bytes were retained. This is AOT generation, not a compiled alternate
application, live rendering, or GPU proof.

Next, build an immutable local 540 profile and verify actual viewport,
scissor, MSAA color+depth, half target and output at a fixed iOS drawable.
Compare in-game UI/post-processing, query and CPU readback against stock
720 with identical inputs. Game-baked UI also changes resolution; the
UIKit HUD and output remain separate. Do not claim scene-only scale.
Do not relax checked_profile or add the unverified choice to the menu.
A production selector needs separate pinned boot+AOT pairs and a namespaced
AOT table; share the ROM/graphics pack only if compatible and measure size.

## Immutable proof link and live opening matrix

The optional private profile output regenerates runtime patches.bin too:
reusing 720p runtime patches would overwrite the baked 540p literals. Both
the proof generator and special linker validate the runtime table against
the exact sealed boot image. The default linker still refuses non-720p.

The diagnostic-only Play link passes the intended dimensions at build time.
Release packaging does not set the experimental selector. Indexed and
fullscreen traces record actual texture/depth/MSAA and draw dimensions.
The headless Mini control also renders the final display shader into an
independent Metal target; this is GPU evidence, not CAMetalDrawable or iPhone
presentation evidence.

All three fresh-start Mini runs mounted the same ROM and graphics volume,
loaded 16,041 functions, and completed the same 500 flips without an error:

| Native guest VideoOut registration | Final offscreen Metal presentation | Result |
| --- | --- | --- |
| 1280x720, pitch 1280 | 1280x720 | pass |
| 960x540, pitch 1024 | 1280x720 | pass |
| 1280x720, pitch 1280 | 960x540 | pass |

These opening captures alone are not a scene correctness or battle claim.
Both iPhoneOS arm64 and Mac proof executable links succeeded. No IPA and no
physical phone execution.

### First failure and exact correction

540p stopped at flip 885 in the dual-color resolve. Typed diagnostics showed
logical source and destination 960×540, physical pitch 1024, original
BGRA8/MSAA tile descriptor unchanged, and mapped second target. The existing
code wrongly equated physical pitch and logical width. The unchanged
shadPS4/PS4 Native macro-tile code computes a 128×64 tile for mode 14, BGRA8,
2× samples, base-console tiling. The test profile now accepts only the
derived pad for this specific 540p source. The fallback examines the entire
1024×576×8-byte mapped source, requiring true uniformity before synthesizing
the linear texture. Stock descriptor conditions do not grow looser.
Tests reject unpadded/mis-padded 540, wrong dimensions, a replaced profile,
and out-of-bounds sizes.

A two-profile linker must namespace every variant-defined symbol (the
local object's exact exports are f_<hex>, d_<hex>, bb_recomp_init, rc), not
just rename its entrypoint or substitute four objects. Generated direct
calls and shared global pointers would otherwise cross bundles. Select one
sealed AOT table and matching boot/patch pair before guest initialization,
then lock dimensions for that process. Never fallback to a different table
after attaching a loader or starting guest code. One 540 arm64 executable
is 43,765,712 bytes; its raw AOT objects are 39,935,592 bytes, and the four
changed raw objects 4,961,280 bytes. These are inputs, not estimates of a
shipping dual-profile IPA. A prototype should measure exact linker and
compressed resource overhead before approval. The game image stays external
and shared.

### Native Mini battle result after descriptor fix

Same local ROM and shader volume, fresh run directories, headless established
credits/menu/battle driver. The 720 control and padded 540 proof both satisfy
the complete 720-frame comparison window, with anchors 3102 / 3101 and no
unexpected termination (bounded replay stop only). The captured actual main
indexed color/depth texture and viewport changed from 1280×720 to 960×540
at MSAA2; a half color/depth path changed from 640×360 to 480×270. A 2048²
shadow allocation and a separate 1920×1080 raster pass remained. Example
recorded main viewport/scissor origin is full-size at (0,0); there is no
exhaustive clip, guest HUD or post-effect visual acceptance yet. The
independent final offscreen GPU output was 1280×720 for both. Stock internal
720 remains 720 if only the final target is 960×540.

The run's host slot flag rates were 55.921 / 59.473 per second. Texture
readback and comparison overhead was 1.274 / 0.535 ms per output,
respectively; logs are not a clean GPU-only performance claim and not
physical iPhone FPS.

### Independently selectable local proof

Normal release link remains single-profile. The explicit local-only paired
link declares two auditable static AOT domains. LLVM Mach-O symbol relocation
renaming changes all profile-owned definitions **and references**; each set
has 32,084 approved definitions, no duplicate/weak exports, no original or
cross-domain references, and unchanged unresolved host ABI imports. The
runtime table pointer is chosen only once, after exact selected Game or
Game540 boot/runtime-patch/content digest checks and before guest initialization.
Invalid mixed pairs are refused; missing/invalid alternate files hide that
menu item and stale selections fall back to the unopened stock profile.
Stock defaults and guest engine pacing are unchanged. Neither resource
profile duplicates game ROM or graphics. The alternate internal menu
describes game UI scaling; the output menu remains independent.

The exact paired Mini binary completed 500 flips with default 720 and with
selected 540. Both mixed profile combinations were rejected before VideoOut
registration. Exact paired iPhoneOS arm64 link and its normal Metal audit
passed. The executable grew from 43.76 MB to 79.14 MB raw; stand-alone
compression of text plus the additional boot resource implies roughly
16.72 MB additional compressed payload (not an IPA measurement). No signing,
distribution, physical iPhone UI, or phone runtime proof.

A future approved signed package would keep the original Game/Pair.plist,
Game boot/patch/content, and shared external ROM and shaders. Only the three
verified runtime assets for the new profile belong in Game540/. The fixed
proof loader and paired executable are not interchangeable. Keep the paired
profile opt-in out of ordinary production/sign helpers until release artifact
inventory, exact executable/asset pairing, device UI, and on-device first
battle are approved. Raw or generated game files are not committed.

Same **paired** executable rerun (no signing or phone):

- 720p: anchor 3102; frames 3762 to 4482; complete, passed.
- 540p: anchor 3101; frames 3761 to 4481; complete, passed.
