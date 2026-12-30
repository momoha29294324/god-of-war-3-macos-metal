# nxnative reuse

The upstream source is [seedds/nxnative at 0c679a982d70d043a5d824ca625557f18e237d4c](https://github.com/seedds/nxnative/tree/0c679a982d70d043a5d824ca625557f18e237d4c).
See LICENSE for the MIT terms and authorship.

The headers and their tests are byte-for-byte imports. The two slices in
`vrange.inc` are lines 1743–1752 and 1760–1846 of `dm/gfx/nvn/nvn_mtl.m`
(blob `f19bfd6843d5bbd4a2c655b294b784edf5336772`). They contain the range
types and the cell, insertion and removal routines. The omitted lines
instantiate Switch-specific global pools. PS4 adaptation lives outside
this directory.

The encoder extracts use the same blob, without formatting changes. Ranges
are inclusive and in original order.

| File | Lines in nvn_mtl.m | Purpose |
| --- | --- | --- |
| encoder.inc | 3781–3793, 11523–11530 | Metal 4 wrappers and encoder shadow |
| dynamic.inc | 11528–11529 | Same mask constants for the C register decoder |
| argument.inc | 190–191, 194, 3825–3830, 3837–3849 | Vertex and fragment argument table updates |
| apply.inc | 33795, 33807, 33812, 33820–33823, 33825, 33833, 33835–33836, 33844–33845, 33873–33874, 33877, 33880–33882 | Apply changed state after translating guest values |

The adapter supplies PS4 values before the state comparisons. NVN mesh
batches, command capture, vertex stride overrides, origin swizzles and
Switch-specific depth workarounds have no counterpart in this draw path.

The pass adapter uses the following exact slices of the same blob and
the complete upstream header `dm/gfx/nvn/nvn_depth_clear.h`.

| File | Lines in nvn_mtl.m | Purpose |
| --- | --- | --- |
| pass_clear.inc | 11456 | Deferred depth and stencil values |
| store_state.inc | 11621 | Per-attachment write information |
| pass_load.inc | 12485–12494 | Load actions for each plane |
| pass_store.inc | 28499, 28501–28512, 28522 | Store suppression proof and action selection |
| pass_record.inc | 37926–37927 | Record depth and stencil clear |

PS4 supplies the write masks. The GNM adapter uses the proof for loaded,
unchanged planes only. It has no NVN texture families, future command-list
scan or NVN framebuffer snapshot cache.

`post_claim.inc` contains lines 5848–5854 of this blob. The adapter
associates the lock with its queue. The upstream caller keeps the lock
through execution. GNM guest writes can block or fail. The adapter sets
`claimed` under the original lock, releases it while running those writes,
then reacquires it before posting progress. This permits timeout and failure
reporting. A claimed record stays live and unpublished until all writes
succeed. A failed action poisons the queue and suppresses subsequent actions.

## Metal 4 readback

The single line in `texture_buffer.inc` is the unmodified
`enc_b_copy_texture_buffer` at line 3875 of the public blob above.
`mirror_buffers.inc` is lines 12084–12102 of `dm/gfx/nvn/nvn_mtl.m`
in the local nxnative revision `ae275e9e054fa90258295a70fed732c6f54fddca`
(blob `d4362a9fb78cae16dff89f7b99f9c7df9dfa6d87`, same MIT license).
It supplies the original size classes, limits and locking for
`mrbuf_get` and `mrbuf_put`. The GNM adapter supplies the device,
residency and completion target. The upstream texture format conversion,
package mirroring and Switch memory layout do not apply to RG16Float.

## Segmented queue submission

From the public `nvn_mtl.m` blob `f19bfd6843d5bbd4a2c655b294b784edf5336772` at
`0c679a982d70d043a5d824ca625557f18e237d4c`, copied without edits.

- `cut_policy.inc` contains lines 37077–37082, 37087–37101 and 37150–37151.
  These are the cut and long-pass thresholds, readiness and busy limit.
- `cut_impl.inc` preserves the remaining lines 37083–37086, 37102–37149 and
  37152–37193 of the original implementation as the adaptation reference.
  NVN record cursors, Switch render targets and global state are specific
  to that backend. The Mac replay adapter owns one allocator per flight,
  keeps segment resources until its final fence and accounts for each
  separately committed command buffer.

## Upload arena

`arena_types.inc` and `arena.inc` are unmodified lines 5534–5536 and
5538–5570, respectively, of local nxnative `dm/gfx/nvn/nvn_mtl.m` at
`ae275e9e054fa90258295a70fed732c6f54fddca` (blob
`d4362a9fb78cae16dff89f7b99f9c7df9dfa6d87`). The omitted line 5537
defines the process-wide pool. GNM supplies one pool per queue, bound
to its own completion counter, device and residency set.

## Per-encoder GPU timing

`gpuprof.inc` contains the complete counter-heap profiler, unmodified
lines 3613–3748 of public `nvn_mtl.m` at
`0c679a982d70d043a5d824ca625557f18e237d4c` (blob
`f19bfd6843d5bbd4a2c655b294b784edf5336772`). It includes the independent
busy heap slots, optional periodic selection, start/end timestamps and
the asynchronous shared-event report. The adapter supplies the GNM queue,
completed submission event and draw counts. The NVN bandwidth counters
have no PS4 equivalent in this adapter and must not be interpreted as
measured bandwidth.

The original `dm/tools/gpuprof.py` and `dm/tools/tests/test_gpuprof.py` from that same commit accompany the encoder log format.

The Metal 4 command allocator extracts use the same upstream blob.
`allocator_limits.inc` is lines 174–177, `allocator_begin.inc` is
3470–3479 and 3487–3490, and `allocator_seal.inc` is line 6053.
The omitted block implements a separate allocator profiling mode that
replaces the allocator every submission. The Mac adapter uses the normal
shared mode. The pool belongs to one replay queue. GNM advances the frame
at the end of a PM4 job and tracks ordered CPU completion per submission.

`present_queue.inc` comes from lines 1466–1467 and 1469–1478. The Mac
window uses the same separate Metal 4 queue, feedback thread, shared
events and three command buffers. The omitted dispatch-specific marker
belongs to the NVN diagnostics. `present_copy.inc` (39313–39368) is the
unchanged copy reference. GNM uses its existing byte-preserving swizzle
and gamma compute pass in place of the NVN blit. Frame generation has its own optional presenter described below.

The visibility pool uses the same blob. `visibility_types.inc` is lines
3128–3135, `visibility_take.inc` is 3139–3140 and 5519–5531,
`visibility_pass.inc` is 12661–12663, `visibility_begin.inc` is 3498
and `visibility_seal.inc` is 6006. Per-queue fields replace the globals
at 3136–3137. The adapter retains overflow buffers through the existing
flight and resets Metal counters on pool reuse. GNM snapshots paired
ZPASS words inside a pass, so offsets are per draw and each event adds
only the new range to its queue's running count.

`zero_buffer.inc` is the unchanged body of `zero_buf` in the same public
blob, lines 8636–8644. The Mac adapter replaces the process-global storage
on line 8635 with per-queue fields, retaining the old generation in every
flight that referenced it. Only immutable null vertex inputs use this path.

`ix_minmax.inc` is the unmodified `ix_minmax` function, lines 17394–17400
of the same public `nvn_mtl.m` blob. GNM passes only 16- or 32-bit
indices, checks the signed length and applies the signed base vertex
after both reductions. We deliberately scan each live range. The adjacent
`ix_range` cache requires NVN dirty stamps for every guest writer, which
the Mac guest does not provide for uninstrumented CPU stores.

`ub_slot.inc` contains lines 27394 and 27414 of the same `nvn_mtl.m`
blob. The two lines retain the uniform snapshot table limits and slot
calculation from `ub_snap`. The GNM adapter defines UBQ_MAX as in
upstream and compares the current bytes while the guest mapping is held.

## Metal 4 recording on macOS

[dm/gfx/nvn/nvn_rec.h](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_rec.h)
at the same commit, blob `a5211970da4a2e3e5b043b174d97a7ad0deeab35`.
The slices below are byte-exact, with inclusive line numbers.

| File | Lines in nvn_rec.h |
| --- | --- |
| rec_types.inc | 86–101, 105–121, 130–131 |
| rec_exec.inc | 242–243, 245, 249, 273–274 |
| rec_calls.inc | 277–334, 336–337, 339, 343–346 |
| rec_worker.inc | 348–350, 352–366 |
| rec_blocks.inc | 369–375, 377–390 |
| rec_producer.inc | 391–416 |
| rec_proxy.inc | 444–539, 542–544, 548–553 |
| rec_execute.inc | 368 |

`MetalRecord.h` assembles the retained-object records, 2,048-call blocks,
FIFO, worker, pool, drain and Objective-C stand-ins. The worker keeps its
upstream QoS. The Switch frame deadline and uniform copy thread are absent.
The Mac adapter caps the pool at 16 blocks, measures encoding CPU and
producer waits, and checks encoder creation. GNM adds exact-grid dispatch,
whole-texture copies and ordered residency binding.

Only the main replay owns the single producer. Its two reusable argument
tables outlive the worker's last call. Short-lived tables keep the upstream
retaining path.

## Queue submission on macOS

The following slices are from the same pinned MIT sources. The worker
also includes the upstream idle flush loop in lines 355–362.

| File | Source | Lines |
| --- | --- | --- |
| rec_note.inc | nvn_rec.h | 123–128 |
| rx_types.inc | nvn_rec.h | 149–153, 156–157 |
| rx_progress.inc | nvn_rec.h | 165–166, 172–176, 183–188 |
| rx_pending.inc | nvn_rec.h | 193–194 |
| rx_commit.inc | nvn_rec.h | 205–207 |
| rx_retire.inc | nvn_rec.h | 230–232, 240–241 |
| rx_ready.inc | nvn_rec.h | 250–260 |
| rx_end.inc | nvn_rec.h | 275–277, 340, 342 |
| rx_submit.inc | nvn_rec.h | 555–560 |
| rx_res_op.inc | nvn_mtl.m | 247, 249 |
| rx_res_put.inc | nvn_mtl.m | 562–565 |
| rx_res_apply.inc | nvn_mtl.m | 1036–1037 |
| rx_res_drop.inc | nvn_mtl.m | 1052 |
| rx_seal.inc | nvn_rec.h | 211–212 |
| rx_cut.inc | nvn_rec.h | 189–192 |

`MetalBatches.h` and `MetalRecord.h` retain the original 48-buffer
limit, shared event progress check, immediate copy cuts, FIFO, timed idle
flush and RO_NOTE handoff. The application owns one Metal 4 queue progress
event per replay. Only intermediate command buffers from the same guest
generation can wait in the batch. The final command buffer forces submission.
The worker enqueues the generation signal after a successful terminal commit.
The producer waits for the resulting note before scanout. A query prefix can
instead proceed directly to its same-queue successor. Teardown drains the worker.

Mac and iPhone use the original res_q_put for each set. The producer retains
flight additions through retirement and records an immutable pointer list
for each new range. The worker bulk-adds those allocations and commits the
changed flight set once per physical submission, including idle flushes.
Persistent arena changes still run in producer order. Real residency changes
and queue submission share the upstream commit lock. The worker begins
each command buffer after its predecessor ends, preserving allocator order.

One physical commit supplies one GPU feedback span. Intermediate segments
have no PM4 completion effects, so the last member's options handle errors
and timing for the whole batch. The GNM timeline retains guest notifications,
queries, writeback, residency and resource retirement. The NVN uniform copy
queue, stamp-based division of GPU time and cross-generation signal deferral
are not used. With DM_NVN_SUB_MERGE=0 the producer accounts for queued work
as well as GPU progress before making a cut. DM_NVN_SUB_MERGE=1 enables
the full busy segment policy for comparisons.

## On-device Metal 4 archive

`MetalArchive.m` adapts seedds/nxnative (MIT, [license](LICENSE)),
local revision `ae275e9e054fa90258295a70fed732c6f54fddca`,
`dm/gfx/nvn/nvn_mtl.m` lines 4603–4630 (user list convention),
6639–6910 (CaptureBinaries, separately owned serializer epochs and append
flushes), 7030–7032 (direct archive lookup). GOW3 uses its own GNM exact
Metal 4 descriptors and TSV schema; it does not use nxnative's NVN
unspecialized colour bases, on-the-fly substitutions or Metal 3 fallback.
nxnative's compute rows describe work but do not use that render-base archive.
GOW3 also round-trips its supported Metal 4 gameplay compute descriptors.

### iPhone performance-log source map

The TouchNX production nxnative backend pin for these additions is
`fc8334dbdbdf797bbd3dd290770d9739db03b472`, MIT (same LICENSE). The
following are byte-for-byte slices, with original order and whitespace:

| Imported file under dm/ | Source blob and lines (inclusive) |
| --- | --- |
| gfx/nvn/timing_state.inc | dm/gfx/nvn/hle_nvn.c `c27c1276a29111dcb30d397498cc08d0116e1a9e`, 2119–2120, 2144–2145, 2156 |
| gfx/nvn/timing_rows.inc | same blob, 2237–2248 (first three rows of tsummary, no reordered sample or new threshold) |
| gfx/nvn/power_snapshot.inc | same blob, 2162–2170 (Mach task-power counters) |
| gfx/nvn/present_gpu_note.inc | dm/gfx/nvn/nvn_mtl.m `9e727777c4df8deaa2e927f76246fd5a780a38c9`, 20753–20763 (entire present_gpu_note) |
| ios/power_watch.inc | dm/ios/Sources/front_ios.m, 370–384 (entire front_ios_power_watch and providers) |

`packaging/ios/NxTiming.c` supplies the GNM inputs. See
`docs/ios-device-log.md` for each adaptation and its limits.

## Texture usage and owner-controlled replacement (Mac)

`dm/gfx/nvn/texture_pfv.inc` is a verbatim MIT-licensed extract of
`nvn_mtl.m:6266–6285` at public `0c679a982d70d043a5d824ca625557f18e237d4c`
(blob `f19bfd6843d5bbd4a2c655b294b784edf5336772`). It includes
`pfv_pair`, `g_pfv_srgb`, `pf_srgb_linear` and `tex_need_pfv`. Verify:
`git -C "$NX" show "$REV:dm/gfx/nvn/nvn_mtl.m" | sed -n '6266,6285p' | cmp - packaging/ios/third_party/nxnative/dm/gfx/nvn/texture_pfv.inc`.

The GNM adapters `../../TextureUsage.h` and `../../TextureUpgrade.h`
reuse the upstream workflow, not an inert copy of the NVN pipeline. Source
reference: `nvn_mtl.m` 6781/6840–6909 (legal usage and exceptions),
6916–6988 (base descriptor, slice/mip copy, view and lifetime),
12267–12320 (pre-encoder render usage), around 15477 and 25952 (sampled
views and mirror writes); `nvn_owner.m:624–667`, blob
`b93d7c85bf5101f03b5c82c619749031c7049ba5` (all-name rename), plus
`tu_upgrade:895` and `ua_upgrade:35696` in `nvn_mtl.m`. The upstream
table answers only if PFV is needed, not if a Metal view is legal.
GNM tightens owner publication: reconstruct all views with their actual
parent-relative offsets/swizzle, verify physical mapping/content, and
replace preflighted existing slots without growth, or publish nothing.
The existing Metal 4 flight holds old and new allocations until GPU
completion; recording alone is not a completion signal.

NVN sparse/package/atomic/front-buffer and zero-on-invalid initialization
branches are not reused. These have no corresponding eligible GNM target.
VideoOut/backing, X32_Stencil8/depth, exposed shared readback, integer
transfer, explicit shader writes and unsupported shapes retain their original
usage. True MSAA copying is not attempted; the supported 2× BGRA views are
same-layout only. No texture asset conversion is performed.

## Material memory

The Play renderer adapts the policies from nxnative (MIT) revisions
`0543748d7`, `2e9590289` and `df2eafb69` in `dm/gfx/nvn/nvn_mtl.m`.
`CachePressure.h` uses the 256/512/768 MiB thresholds and bounds the
additional trim to 64 completed idle images per sweep. A failed allocation
still triggers immediate reclamation. iOS reports process headroom. Both
hosts observe system pressure and Metal usage. Ten healthy sweeps allow a
32 MiB increase in the mapping cache cap, up to its original 192 MiB.

`TextureReduction.h` and `Material.inc` apply first-upload mip selection
to sampled GNM 2D BC textures. Guest GCN image operations and dynamic
samplers gate the optimization. An exact-coordinate use promotes the
cached image to its full mip chain. The original physical span continues
to drive invalidation. Guest memory, attachments and readback stay intact.

## Optical-flow presentation

Source revision `198b0b1154266e245a800e6afc4fd4ebd415c59c` of the local
nxnative-private checkout, MIT. The shader and its license in `dm/gfx/msl`
are byte-exact imports. The Metal 4 port uses these inputs.

| Source | Blob | Play implementation |
| --- | --- | --- |
| `dm/gfx/msl/fgwarp.metal` | `e3c4b7819da444cd913b152d9c4d9658d180956e` | Offline Metal 4 library embedded in the Play executable |
| `dm/gfx/nvn/nvn_fg_flow.inc` | `29893b0f63256bd1abb05d54032818e246e933e0` | `FrameFlow.h` preserves the three-frame history, pyramid, search parameters and dispatch order |
| `dm/gfx/nvn/nvn_fg.inc` | `671403142a660f4c5d577b98b1f9d356369d19d5` | `FrameSchedule.h`, `FrameGeneration.h` and `FrameGeneration.inc` adapt the fixed-rate paired timeline and display-link midpoint clock |

Both hosts use the gamma-corrected VideoOut ring, existing crop and spatial
output pass, and the same lifecycle-aware Metal 4 commit gate. The serial
worker receives completed captures from the ring feedback queue. Each of
three slots owns an original and a generated texture through GPU feedback.
Separate Metal 4 compute and display queues let an original meet its deadline
while an optional midpoint is still running. Session replacement discards
pending jobs. A gap in source tickets or a time gap over 1/15 s resets history.
The phone can request 48/80 Hz on ProMotion as in `front_ios.m`. The Mac
requests the current screen clock for those rates on fixed-refresh displays.
The automatic source mode, experimental scheduling overrides and MetalFX
interpolator are excluded from this port. Spatial MetalFX remains independent.
