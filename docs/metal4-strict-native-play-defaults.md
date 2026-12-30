# Strict shared Metal 4: default policy

Mac and iPhone Play use the same Metal 4 submission, upload and constant reuse code.

- Mobile Play installs the native exact-color request before UIKit creates the screen. The existing Apple5 and per-surface checks still decide eligibility; invalid or unsupported requests fall back to legacy. Explicit launch values win.
- Install the 128-draw long-pass split before Replay reads the vendor policy. The regular encoder-boundary cut remains 64 draws. Explicit launch overrides still win.
- With the default recorder, 224 accumulated draws can follow one in-flight submission when no recorder commit is queued. A busy queue preserves the count until a real cut. Explicit cut or busy limits and merging retain their own controls. The encoder thread receives blocks of at most 768 calls, with earlier publication at pass boundaries. Publishing CPU records does not signal a guest fence.
- Both hosts wait for prior writes before fragment work. Indexed vertex reads retain compute and blit dependencies. The first draw using vertex textures in a pass also waits for prior render writes. Each pass can reuse its own BGR views by exact texture and format.
- A scaled VideoOut texture can be copied on the presentation queue once all its writes have completed. Hold the source through successful copy feedback, wait for the destination's readers and revoke eligibility on scene resize. Direct writers stay on the game queue. Publish the completed copy at the original deadline without placing another signal behind later draws.
- iOS Play declares [LSSupportsGameMode](https://developer.apple.com/documentation/bundleresources/information-property-list/lssupportsgamemode) like the Mac app. The system and the player control activation.
- Play uses the existing GNM QoS scheduler hint, not a hard priority. VideoOut reuses the Mac queue attribute with the same explicit 0 override. The pthread setter's original error response is retained. Phone scheduling and thermal effects still require device observation.
- Both Play SDKs default to the existing Mac -O3 for translated guest C, with the same strict floating-point and alias flags. G3_AOT_OPT=1/2/3 still wins; G3_MAC_AOT_OPT remains Mac-only. The non-Play phone probe keeps -O1. Use G3_AOT_OPT=1 for older capture comparisons.
- Residency, eviction, depth bounds and texture modes keep their existing device checks. Optional GPU/index/material experiments, query switches and extra merges keep their independent defaults.
- The mobile entry logs environment requests, Replay logs the effective cached split, Screen logs the Apple5 decision, and AOT receipts identify actual compiler flags. None of the startup tests by themselves proves gameplay, frame rate or background recovery on a phone.

## Normal Play budgets, 2026-12-27

| Recommended GPU working set | Pending submissions | Read-only uniform snapshots by default | Default sampled texture budget |
| --- | ---: | --- | --- |
| Below 12 GiB | 6 | On | 192 MiB |
| At least 12 GiB | 512 | On | Derived from the GPU memory policy |

The limits count pending submissions. Several can belong to one frame.
Slots are allocated on demand. The non-Play probe and the first-battle
diagnostic retain three submissions and default uniform reuse off below
10 GiB. The first-battle uniform control stays independent.

The M2 Air reported 12,713,115,648 bytes. A guest frame can seal several
query and VideoOut submissions. Six slots allow the worker to begin
the next group while earlier submissions retire. It leaves the display ring,
fence dependencies and command buffer boundaries unchanged. See Apple's
[command buffer guidance](https://developer.apple.com/library/archive/documentation/3DDrawing/Conceptual/MTLBestPracticesGuide/CommandBuffers.html)
for the CPU and GPU scheduling tradeoff. The limits above are local choices.

`G3_UNIFORM_SNAPSHOTS=0` or `1` overrides the default. Reuse requires an
eligible read-only binding and matching bytes within the same encoder.
Shared buffer windows cache the retained Metal buffer's CPU and GPU bases
and length. Each lookup still resolves the guest mapping, and a submission
retains the old window even if another lookup replaces the cache entry.
The serial producer can reserve the next 256-byte-aligned slice of its
current upload page. Reuse of a submitted page still requires completion.

When performance diagnostics are enabled, iPhone logs the effective
`Metal 4 policy` every 60 outputs and `Metal 4 uniform snapshots` every
60 GNM jobs. These windows can differ. Compare temporary allocations
(`MiB staged`), worker waits, and confirmed presentation times separately.

The `GPU spans` line uses [Metal 4 commit feedback](https://developer.apple.com/documentation/metal/mtl4commitfeedback)
received during each reporting window. It merges overlapping intervals even
when callbacks arrive out of order. Only gaps between observed intervals
count. Window edges and other queues are excluded. This measures coverage of
the game queue timeline, not hardware utilization. The per-seal figures sum
durations before merging, just like `Metal 4 replay`. A query seal includes
all the work in that commit. Missing or invalid timestamps and interval
overflow suppress coverage. Timing adds no GPU submissions or waits.
