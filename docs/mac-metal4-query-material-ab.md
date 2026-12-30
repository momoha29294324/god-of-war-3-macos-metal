# Mac Metal 4: opening battle, query publication and material layout

Local M2 mini; 1280×720, CUSA01740 full game image, no generated frames. Compare the same binary within each experiment. No shader, render resolution, or sample-count reductions in the default 2× comparisons. The retained signed Submit package is unchanged. Local logs, per-run inputs, screenshots, generated libraries, and game files do not belong in Git.

## Producer or conservative wait?

On the handoff baseline 109/112 the window ending at output 4020 had roughly 6 ms of predicate wait. The wait overlaps GPU execution; subtracting it from the frame time is invalid. New run 113 completed all 660 output comparisons but did not exit the AppKit menu tracking loop after the bounded guest run; it is **not** a passing host run.

Run 114, opt-in physical ZPASS trace and GPU sample every 20 jobs, single-sample compatibility mode: at job 4020, the predicate touched *both* endpoints of pair 227 (of 552) in issued generation 14860. No uncertain mapping or unrelated CPU writeback was reported. The bounded disjoint-range table overflowed, so exact membership was independently checked against the individual physical log records. Waiting was necessary here. An interval-envelope optimization alone cannot remove this stall. In three focus jobs 3980/4000/4020, mean timed encoder sum was 14.812 ms and first-to-last GPU span 17.504 ms. At 4020 itself the depth/query pass was 0.388 ms (555 draws), while the larger 720p color+depth pass was 5.319 ms (340 draws). These are sampled GPU timestamps, not full-run FPS.

## Opt-in experiments

* `--trace-query-spans`: log physical ZPASS destinations and predicate producers/reasons on every 60th job. `--exact-query-spans` uses a bounded physical union, falling back to the conservative envelope on overflow. Keep alias/remap/unknown-flight and ordered writeback gates active; no previous-frame predicates.
* `--optimize-materials`: for successfully cached shader-read-only immutable shared material textures, batch Metal 4 `optimizeContentsForGPUAccess:` commands at the real submission boundary. The original upload, swizzles, mip levels, texture identity, physical invalidation, and residency stay intact. No blit to a second copy. Use the same ordered native queue and retain the textures until GPU completion. The command is a new adapter opcode next to the existing texture-to-texture opcode in the nxnative-based recorder, **not** a new fallback renderer. Reference: Apple's installed Metal SDK, `MTL4ComputeCommandEncoder.h::optimizeContentsForGPUAccess:`; recorder provenance/license is in `packaging/ios/third_party/nxnative/README.md`.
* `--batch-query-post`: put consecutive ZPASS operations for exactly the same buffer and generation in one ordered completion block (≤64 entries). Preserve individual cumulative counts, physical destinations and every one of the eight counter writes. A different buffer, label, other completion action or a submission is a hard boundary. This is a GNM-specific adaptation of the project's existing ordered writeback flow, not speculative predication.

The primary rate below is adjacent pixel-different scanouts per second; drawable presentation is counted separately. Neither is a universal upstream geometry-frame counter. All probes and HUD must be off for comparison timing except when explicitly marked. Fixed input controller tolerance does not guarantee identical draw counts or bitwise-identical complete game frames.

## Default 2× MSAA, no profiling timestamps: material layout ABBA

| Run | Prepare GPU layout | Different outputs/s | Slowest 60 outputs/s | At 4020 | Drawable/s | GPU feedback ms/output | Draws/output |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 115 | off | 54.687 | 47.148 | 49.716 | 29.917 | 16.493 | 1966.3 |
| 116 | on | 56.863 | 49.211 | 49.211 | 30.000 | 16.165 | 1923.9 |
| 117 | on | 54.342 | 47.533 | 47.533 | 30.000 | 16.970 | 2033.0 |
| 118 | off | 54.690 | 47.626 | 47.626 | 30.000 | 16.826 | 1973.2 |

All four runs: signed thin binary `6a137ad475f90afccbe8a496fdb937aa246fedfe4e3a321577740ce99032f935`, run_ok and measurement_complete, anchor 3101, 660/660 differing adjacent outputs over eleven windows, no generated frames; one prelude input skipped. Rates aggregate to 54.688 off and 55.574 on (1320 differences / total time each). The direction reverses in pair 117/118; no reproducible speedup or 60 FPS conclusion. Leave the opt-in **off**. Drawable presentation timestamps are real: in diagnostic run 114, 338 confirmed callbacks occurred across 660 output comparisons. This records app-window presentation, not the physical display refresh setting. Do not change system display settings to mask it.

The real Metal test uses a two-layer, four-mip shared texture filled with distinct data, the actual material cache/submit path, and readback across synchronous and recorded modes. The separate timeline fixture crosses a 64-entry visibility-block boundary, inserts an ordered non-query marker and checks that it observes precisely the earlier result before more writes to the same address. These synthetic checks do not establish game-wide pixel equivalence.

## Next structural test (not yet run)

Join the existing 114 program tags and encoder stamps on **both** GNM job and encoder ordinal. The slow 720p single-color, depth-tested pass starts with the same PS identifier `07a30697c820f9a9` in all three focus jobs even though the ordinal changes:

| Job | Previous / heavy encoder | Heavy draws | Heavy time | Change in diagnostic segment |
| --- | --- | ---: | ---: | --- |
| 3980 | 28 / 29 | 201 | 2.868 ms | 7 → 8 |
| 4000 | 25 / 26 | 323 | 3.691 ms | 1 → 2 |
| 4020 | 25 / 26 | 340 | 5.319 ms | 1 → 2 |

The preceding render encoder also has one 720p color target, depth, and two loads in all three jobs. Same shape does **not** prove same backing, and a first-PS label does **not** prove that shader consumed the entire time. At the next available GPU window, add opt-in labels at pass open/close: queue generation and real segment; base texture/allocation, view, level, slice, sample count and writes for each attachment; break reason (target, hazard, query, long pass, etc.); and per-PSO contiguous draw ranges. Collect on the default full-fidelity 2× build **before** choosing a new merge. Only if the identities and load/store needs actually match and no alias, readback, predicate, or ordering barrier intervenes, A/B a *local* compatible-pass continuation. If they differ, keep the split and measure the most expensive PSO draw ranges inside the heavy pass. Do not globally disable barriers or infer shader cost from draw count.

## Default 2× MSAA, no profiling timestamps: query-post ABBA

| Run | Batch query blocks | Different outputs/s | Slowest 60 outputs/s (4020) | GPU feedback ms/output | Worker wait ms/output | Draws/output |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 120 | off | 55.183 | 50.572 | 16.637 | 4.527 | 2036.7 |
| 121 | on | 55.173 | 47.346 | 16.454 | 4.070 | 2020.1 |
| 122 | on | 56.727 | 47.324 | 16.247 | 4.727 | 1953.4 |
| 123 | off | 56.711 | 49.891 | 16.274 | 4.531 | 1982.2 |

All four used `419c4266f0e316f113210af5d1ef1953b34e8a6f6ba9a3e99284e896ae0930e5` with unchanged material layout; anchor 3101, 660/660 different each, run_ok, measurement_complete, confirmed drawable presentation 30/s. One prelude input skipped each; no common-input pixel-equivalence claim. 119 was a separate previous binary, completed its sampling window but logged WAIT_REG_MEM during shutdown and failed run_ok; excluded. In 121 the 660-output interval published 692,834 events in 11,753 blocks, and the window ending 4020 published 60,606 in 1,044. The callback count fell as intended. Aggregate different-output rate was **55.937 off / 55.939 on**, while both 4020 windows were slower with batching. The 0.13 ms lower average worker wait did not produce a sustained performance improvement. Keep both gameplay defaults unchanged. The 36 targeted host tests passed on the M2, including Metal API validation, direct/recorded byte comparisons and the alternate publication path. No iPhone run, no broad full-game acceptance.
