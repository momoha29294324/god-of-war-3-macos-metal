# PM4 indirect command buffers

Copied without changes from [ps4-native-mac](https://github.com/manjarqo/ps4-native-mac/tree/40062a1a9fb4dfa06d14e2a4447f8800ec963181) at 40062a1a9fb4dfa06d14e2a4447f8800ec963181.
The source paths are `pkg/runtime/modules/libSceGnmDriver/ps4_gnm_ib.h`,
`tests/host/gnm_ib_chain_test.cc` and `LICENSE`.

# Surface tiling extracts

`ps4_gnm_tile_types.inc` and `ps4_gnm_tile_impl.inc` contain unmodified,
contiguous source ranges from the same `40062a1a9fb4dfa06d14e2a4447f8800ec963181`
checkout. The upstream source includes its shadPS4 attribution and is covered
by the adjacent GPL-2.0-or-later `LICENSE`.

- `ps4_gnm_tile_types.inc`: `pkg/runtime/modules/libSceGnmDriver/ps4_gnm_resources.h`
  lines 1–23 and 211–347.
- `ps4_gnm_tile_impl.inc`: `pkg/runtime/modules/libSceGnmDriver/ps4_gnm_resources.mm`
  lines 1–15, 48–59 and 580–1505.

Includes, namespace context, input validation and the C interface live outside
this directory in `packaging/ios/TileLayout.mm` and `TileLayout.h`.

# CP DMA

The decoder, fill and copy bodies are exact slices of
`pkg/runtime/modules/libSceGnmDriver/ps4_gnm_metal.mm` at the same revision.
`dma_decode.inc` contains lines 529–536 and 539–540, `dma_fill.inc`
557–565, `dma_copy.inc` 577–587. The iOS adapter resolves the sparse VM,
waits for conflicting GPU work and notifies the physical index. GDS and
register transfers require separate handling.

`validate_submit.inc` is the original submit validation at lines
1208–1224 of `pkg/runtime/modules/libSceGnmDriver/ps4_gnmdriver.c`.
The packet byte limit applies to individual DCBs and CCBs. The guest
can submit more than 64 of them in the same call.

# GPU memory and sampled-texture budget

`ps4_gnm_membudget.h` and `ps4_gnm_membudget.c` are complete, unmodified
copies of `pkg/runtime/modules/libSceGnmDriver/ps4_gnm_membudget.h`
(lines 1–186) and `ps4_gnm_membudget.c` (lines 1–305) at the same
`40062a1a9fb4dfa06d14e2a4447f8800ec963181` revision. They include the GPU
memory accounting and the sampled-texture budget, eviction decision and
LRU selection policy. `tex_evict_policy_test.inc` contains the unmodified
independent policy tests from `tests/host/tex_evict_test.mm`, lines 32–39
and 50–128. The adapter and Mac-only test driver are outside this directory
in `tests/test_mac_membudget.py`.

The policy only selects candidates; the renderer must supply accurate byte
counts, monotonic timestamps and completed command-buffer sequences, and
must actually remove the selected entries. Only recreatable sampled textures
belong in the list: GPU-owned render targets, depth and storage images may
contain the only copy of their contents. Selection reorders the supplied
array. The original policy expects trusted inputs; validate configuration
and arithmetic before calling it, including `keep_ms` and `idle_s` conversion
to nanoseconds and the total size of the candidate list.

# Queue labels and PM4 wait conditions

`pending_label.inc` consists of unchanged lines 1–13, 113–120, 223–233,
248–279, 399–427 and 448–450 from `pkg/runtime/modules/libSceGnmDriver/ps4_gnm_metal.mm`
at the same `40062a1a9fb4dfa06d14e2a4447f8800ec963181` revision. This preserves
`PendingKey`, `PendingLabel`, `PendingLabelValue`, `WaitSatisfied`, `WaitMetBy`
and `WaitRegMemReady`. The caller supplies the guest-memory accessor and
the current GNM queue. The original shadPS4 credit and license are included.

# Occlusion queries

`occlusion.inc` is an unmodified source extract from `pkg/runtime/modules/libSceGnmDriver/ps4_gnm_draw.mm` lines 1–22 and 9459–9763. It preserves the original license and attribution, the interval and buffer reference handling, ordered post-GPU aggregation and ZPASS event tracking.

Source pin: [ps4-native-mac 40062a1a9fb4dfa06d14e2a4447f8800ec963181](https://github.com/manjarqo/ps4-native-mac/blob/40062a1a9fb4dfa06d14e2a4447f8800ec963181/pkg/runtime/modules/libSceGnmDriver/ps4_gnm_draw.mm).

# Encoder ordering

These unmodified slices of
`pkg/runtime/modules/libSceGnmDriver/ps4_gnm_backend_metal4.mm`
at the same revision use the conservative model in
[gnm-ordering.md](https://github.com/manjarqo/ps4-native-mac/blob/40062a1a9fb4dfa06d14e2a4447f8800ec963181/docs/gnm-ordering.md).

| File | Lines |
| --- | --- |
| ordering_types.inc | 24–31, 47–48 |
| ordering_render.inc | 731–732 |
| ordering_compute.inc | 758–759, identical to 778–779 for copies |

The Mac adapter supplies the current encoder and translates C++ constexpr
to static const for Objective-C. It always issues the barrier.

# CPU scheduling

`submit_qos.inc` is the unmodified `gnm_raise_submit_thread_qos` at
`pkg/runtime/modules/libSceGnmDriver/ps4_gnmdriver.c` lines 2549–2566
of the same `40062a1a9fb4dfa06d14e2a4447f8800ec963181` tree.
Its Mac submitter call site mirrors line 2569. For the serial dispatch
workers the equivalent queue attribute replaces the pthread call in
`ps4_gnm_draw.mm` (2605) and `libSceVideoOut/ps4_metal_screen.m`
(1195, 1367). QoS is a scheduling hint. It does not change GPU fences.


The shared native Metal replay includes gpu_cache_policy.inc. Its policy
body is the exact pinned ps4_gnm_membudget.c lines 14–150. This excludes
the Darwin VM region walker and task probes, so both production SDKs run
the identical policy without bringing Mac-only process APIs into iPhone.
