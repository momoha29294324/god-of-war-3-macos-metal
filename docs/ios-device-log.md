# Diagnostic log from the iPhone Files app

On iOS, after a crash, hang, missing import, or blank screen, open Files →
On My iPhone → GOW3 → `log.txt`. One app launch writes one file, including
pauses, resumes and long performance captures. Sharing takes a snapshot
of that file. The next cold launch moves the complete file to
`log.prev.txt` and starts a new `log.txt`. After a crash and restart, export
`log.prev.txt` from Files before launching again. File size grows with
session length and diagnostic verbosity. Logs stay local. Mac console
behavior is unchanged.

## What was migrated

Pin: nxnative `ae275e9e0`, `dm/ios/Sources/main.m:241–244` (`boot_env`).
It opens a new Documents log after rotating the previous one and routes
the line-buffered standard error stream before game startup. This port
uses the same early ordering in `packaging/ios/App.m::main` (before
`UIApplicationMain`, guest entry, or Metal). It adapts both Darwin C
standard streams (`fprintf(stderr, …)`, `printf`, related C stdio) to a
synchronous per-launch log. Unlike the upstream raw `freopen`, the sink
recognizes known host record formats and reconstructs useful numeric
fields; it never persists arbitrary console text. There is no background
pipe worker, backlog, or broad x86/guest stdout capture.

The resulting UTC log includes app version, build number, launcher
source revision (or `unknown` when unavailable), expected volumes,
ARM64 guest entry and module/init progress, numeric unresolved-import
slots, original grammar-valid GNM worker stops, packet opcode/offset,
wait/register-command mask, memory failures, VideoOut dimensions and
first flips, Metal stage/runtime error codes, PSO archive milestones,
and active/paused/drained/background transitions. Save paths, image names,
memory pointers, raw guest outcomes and labels, input, credentials,
exception strings, and frame-by-frame trace noise are not persisted.
Host C stdout/stderr and old levelled records share one timestamped file.
The first line notes if stdio capture could not initialize and structured
logging remains available. NSError/unstructured Objective-C console
strings stay out of the file; the relevant sites separately write
stable codes and counters. A game-stop alert also writes one `game-alert`
line before UIKit presents it, even with diagnostics off and without Copy
or Share. It contains the known stop reason, recoverability, and the same
classified shader stage, program, and indexed binding details as the alert
(e.g. `Metal 4 indexed triangles`). Unknown raw error text is not written.
Recognized stdio categories have a per-session rate cap.

The GNM worker writes a separate `gnm-stop` line before forwarding a fatal
error to the guest, even when `G3_METAL_STATS=0`. It uses a fixed host code,
the stage (`walk`, `packet`, `query-finalize`, `submit`, or `writeback`),
and the continuous count of jobs entered by the serial worker. For example:

```text
gnm-stop site=packet code=GNM_REGISTER_RANGE job=2 ibDepth=1 packetWord=1 opcode=0x69
```

`packetWord` is a dword offset in the active DCB or current IB, not an
address or a global offset. `opcode` only appears when the type-3 header and
full packet span are validated. Framing errors can report the relative
position without an opcode. Query-finalization and submission failures do
not guess which packet caused them; async writeback omits the job rather
than misattribute an older completion. Unknown reasons use the constant
`UNKNOWN`; raw messages and guest addresses are never added. The existing
`gnm-worker-stop`, `guest-stop` and `game-alert` lines retain their existing
privacy and recovery policy. If they display `unclassified`, use the
preceding `gnm-stop` line for the stable native failure classification.

For a queue failure, check the first `metal-guest-feedback-error` line.
It records the error domain (`queue4`, `buffer` or `other`) and numeric
code. Interpret them together. Code 1 in the Metal 4 queue domain means a
timeout. An older log with only a number cannot identify the domain.
The commit captures the replay job ordinal, fence, submission reason
(`seal`), direct VideoOut slot (-1 if absent), movie flag, encoder count
and geometry draw count before the callback runs. Segments can share a
terminal fence. A later `gnm-stop` identifies where the CPU detected the
stop. It can refer to a different job than the failing GPU submission.

For a movie job, the second direct write to the same VideoOut slot waits
for the preceding writer's completion before submission. With performance
logging on, `present` in `Metal 4 result waits` includes this wait. The
dependency ends at the job boundary. The setting for display FPS has no
effect on this ordering.

## Native crashes and MetalFX

The logger writes complete lines synchronously. An uncaught Objective-C
exception adds a best-effort marker. For SIGABRT, SIGSEGV, SIGBUS, SIGILL,
SIGFPE and SIGTRAP with default disposition, the signal handler appends a
fixed `fatal-signal` line without locking, formatting, or walking the stack.
It restores default handling so iOS can record the crash. After relaunch,
the new `log.txt` repeats the previous launch's signal once as
`previous-fatal-signal`. The preceding events remain in `log.prev.txt`.
Early crashes, stack exhaustion, SIGKILL, jetsam and interrupted writes
can leave no marker.

When iOS delivers a MetricKit crash diagnostic, `crash-metrickit` records its
build, reporting window end (Unix seconds), signal and Mach exception type.
The following `crash-frame` lines identify up to 64 frames on the attributed
thread by image name, UUID and relative text offset. Use the matching build
for symbolication. Delivery can be delayed or absent. Keep the Apple
`.ips` report for the complete system stack and other threads.
See [Apple's crash reporting guidance](https://developer.apple.com/forums/thread/113742)
and [MetricKit stack fields](https://developer.apple.com/documentation/metrickit/mxcallstacktree/jsonrepresentation%28%29).

The iPhone Air build 28 report traced SIGABRT to ANECompiler growing its
LLVM thread pool inside MetalFX's temporal scaler constructor on VideoOut.
Play now [prepares the scaler](https://developer.apple.com/videos/play/wwdc2022/10103/?time=556)
on the boot thread before guest execution. The cache key uses the initial
scene and drawable dimensions, including odd widths. `metalfx-temporal prepare`
and `prepared` bracket initialization. `play-metalfx` records mode changes
(0 off, 1 spatial, 2 temporal, 3 hybrid). Re-enabling the same size reuses
the compiled scaler with fresh history. A changed input or reconstruction
size requires a new scaler and logs `metalfx-temporal resize` before creation.

## Texture upload failures

If a draw stops at `gnm-stage-texture-error` with `missing=1`, check the
preceding lines. `gnm-stage-texture-source` includes the numeric format,
base and last mip, and whether the descriptor had a nonzero address.
It omits the address itself. A missing binding alone does not identify
the cause.

* `gnm-material-allocation` records a Metal allocation failure. The renderer
  drops CPU scratch and idle guest buffer mappings. After the first failure,
  it limits the mapping cache to 64 MiB instead of 192 MiB. Active flights
  retain their buffers. `windowBytes` counts mappings removed from the cache.
  For 2D BC images, `reused=1` means a matching allocation was detached from
  the sampled texture cache after its last GPU reader completed. Every mip is
  overwritten before use. Without a match the renderer evicts completed
  sampled textures and retries the original descriptor once if it released
  storage. `recovered=1` means storage was obtained. Check subsequent lines for
  read or upload failures.
* `beforeBytes` and `allocatedBytes` are the device's allocation counters
  before and after recovery. `availableBytes` is the iOS process memory
  estimate at the first refusal (−1 on Mac). It does not measure the largest
  contiguous virtual address range.
* `gnm-material-scratch-failed` records a failed temporary allocation.
  Large BC levels upload in tile-aligned bands. A 2048×2048 BC3 level
  needs 512 KiB of scratch, including input and output.
* `gnm-material-read-failed` locates a failed guest read by mip, layer
  and block row. `gnm-material-remapped` means the renderer could no
  longer verify the same backing during a split upload. Neither failure
  publishes a partial texture.

If iOS aborts while laying out the stop alert, the system report can show
`liblangid`, `NSDataDetector` and `UIAlertController` on the main thread.
The same stack occurred with a title-only alert. Runtime stops now display
a panel in the game's existing view without presenting a system alert. The
full diagnostic remains in `game-alert` and the copy and export actions.

## Local validation

```sh
cd tests
python3.12 -B -m unittest -v test_ios_mobile_log test_ios_gnm_stop_log test_ios_lifecycle test_ios_metal4
MTL_DEBUG_LAYER=1 G3_MATERIAL_SANITIZE=1 python3.12 -B -m unittest -v test_mac_material
```

The Darwin fixture injects console output into both streams, verifies the
relative order, privacy and flood bounds, checks a visibly blocked
process before termination, then aborts another process after the last
line. The lifecycle test checks ordered records beyond 512 KiB, repeated
initialization and pause/resume. Only a new process advances the history. iPhone arm64 SDK syntax and
linked package checks are separate; this evidence is not an on-device
launch or Files-share test.

## nxnative frame timing on iOS (source pin fc8334dbdb)

On-device destination and launch order remain the ones above. At this pin,
nxnative's rotate-and-route entry is `dm/ios/Sources/main.m:143–146`.
GOW3 retains its private per-launch host log instead of redirecting raw,
unsanitized guest output through upstream's `freopen`. The imported
`LOG`/`MLOG` messages keep the original `[dm] [nvn]`/`[dm] [nvn-mtl]`
prefix and pass numeric fields directly to that sink. This does not add
a per-second timer, new per-draw writes or an alternate diagnostics file.

| nxnative source (fc8334dbdb) | GOW3 counterpart and interpretation |
| --- | --- |
| hle_nvn.c:2119–2120, 2144–2145, 2156, 2236–2248, 2932–2934, 3009 (tpush/tsummary) | 300 guest present calls per report; original 300-sample ring, percentile ranks, format and over-budget test. Bootstrap.c captures accepted PS4 SubmitFlip timestamps, then calls g3NxFrame from serial VideoOut after successful scanout, outside its flip mutex. Hold is the real guest 1/2/3 vblank setting. New scene generations discard the interrupted interval. Blank and repeated guest flips can count; this is **not** the HUD's rendered-only or confirmed displayed rate. A deadlock before the next 300th flip need not produce another summary. |
| hle_nvn.c:2160–2174, 2234 (power_line) | Identical Mach process counters and units: process CPU, GPU ms/s, energy, P-core share, wakeups and thermal state. First window establishes a baseline; omit the power row if task_info fails or the app crossed a background transition. No Switch guest scheduler or top-yielders field. GPU ms/s is not time for one game's frame. |
| nvn_mtl.m:11520–11539, 11727–11746 (mtl_pso_line), 12039–12101 and 18474–18478 | Original per-report deltas for supported clauses. Time only actual synchronous demand calls from GNM geometry/post/compute after missing their outer in-memory cache. This submit-thread time includes waits/lookup/create, not just compilation. Report render archive lookups from all callers (a miss requires a nonempty candidate set, as upstream); compute archive hits, successful compute builds, lookup/build time use the existing cache call sites. GOW3 has full render pipelines rather than NVN specializations/bases; no synthetic base, hybrid, future, predictor or bundled-archive counters. The pre-existing pso-archive-session renderMiss includes empty archive lookups; it has a different denominator. |
| nvn_mtl.m:20753–20763, 20863–20866 (present_gpu_note) | Same original function, 600 valid command-buffer feedback samples and original p50/p95/max row. GOW3 passes only successful iOS game-drawable bilinear presentation commands, with a dedicated feedback-only lock. This is display-pass GPU time, **not** the GPU time of guest geometry or the number of physically displayed unique images. |
| front_ios.m:370–384 (front_ios_power_watch) | Exact observer/functions; read brightness on the main thread and log initial power state and subsequent thermal/Low Power Mode changes using the same strings. |

Unlike NX's frame-indexed GPU feedback and actual-present ticket ring, GOW3
iOS reuses a VideoOut texture and may coalesce MTKView redraws. It cannot
presently attribute GPU start/end or confirmed on-screen time to a particular
guest frame with the required identity. The NVN submit+present, per-game-frame
GPU, on-screen drops, long-frame causal breakdown and occupancy fields are
therefore **not** emitted with substituted numbers. These summaries can help
distinguish slow guest flips, render pipeline demand, machine-wide thermal
state and display-pass cost; they cannot prove the cause of Build 6's slow
scene from the old log or turn a guest flip into a unique displayed frame.

Validation: the host fixture feeds 20, 100 and 16 ms intervals through the
real rotating log sink and independently exercises the 600-feedback body.
A synthetic source does not validate actual iPhone pacing. No archive, shader,
image, save or user path is emitted by the performance rows.

## Opt-in renderer summaries and Documents/env.txt

The regular nxnative timing rows above are unchanged. To diagnose a slow
game, place a plain-text `env.txt` in Files → On My iPhone → GOW3:

```text
G3_METAL_STATS=1
```

Fully quit and reopen GOW3 once. The log begins with `Metal 4 replay
diagnostics enabled (Documents/env.txt)`. Existing replay, geometry and
result-wait rows are produced every 60 VideoOut outputs; existing GNM
worker CPU time is logged per 60 PM4 submissions (a different denominator).
The summaries re-use the existing Metal feedback and timing measurements;
no per-draw lines are persisted. If enabled by a launch environment, the
breadcrumb instead names the launch environment. Remove the setting or
set it to `0` and reopen to turn it off.

The file follows the TouchNX nxnative backend startup parser
(`dm/ios/Sources/main.m:147–175`, checked in the local
nxnative `caaf5335fdd41594607dddb0814a2729592a5ee6` and the timing source
pin `fc8334dbdbdf797bbd3dd290770d9739db03b472`): trim the outer line, skip blank lines and
lines whose first non-whitespace character is `#`, split on the first
`=`, and do not overwrite an existing value. First accepted file assignment
wins; launch environment values win over the file. Match exact `KEY=VALUE`,
without spaces around `=` or inline comments.

The GOW3 iPhone adaptation accepts ASCII values `0` and `1` for only
`G3_METAL_STATS`, `G3_STRICT_WAITS`, and `G3_STRICT_BARRIERS`.
The strict toggles use the existing GNM wait/barrier paths for controlled
diagnostics; leave them unset for a baseline. There is no bundled
override file. This is a bounded regular-file read (up to 4 KiB; no symlinks,
hard links, pipes, embedded NUL or partial oversized load), performed once
before UIKit and all guest/Metal workers. No contents or attempted values
are echoed into the log. Raw guest stdout/stderr remain filtered, with
per-category rate limits. A normal launch without the three keys
keeps all three flags off. macOS logging and environment behavior are
unchanged.

### iPhone 30 FPS output mode

Only the explicit 30 FPS pre-play output mode starts with a 30 Hz
`CAMetalDisplayLink` from Core Animation. It feeds the existing Metal 4 scanout
path with the callback's drawable, timing admission by that callback's target
presentation timestamp. The guest and Auto still use their existing pacing.
The latest ready ring image is used once, except an explicit retained redraw
for a viewport change, return from the cover, or foreground resume.

When 30 intervals between new picture submissions span 1.05 to 1.52
seconds, the Metal link requests 60 Hz callbacks. A picture
that misses a 30 Hz slot can then use the intermediate tick. Its next slot
starts a full 30 FPS period later. The output cap stays at 30 FPS. Returning
to 30 Hz takes three consecutive windows of the same kind. Either all
three take at least 1.60 seconds each, or each takes at most 1.025 seconds
and at least ten of its 30 intervals include multiple VideoOut publications.
This keeps intermediate ticks available when the game only just reaches
the cap. Gaps over 100 ms reset sampling.
The change applies only to the iOS display link. It leaves the guest flip
interval, Auto mode and Mac replay unchanged.

If the Metal link cannot initialize or stops offering usable drawables while there is
a pending request, it is invalidated before a 60 Hz `CADisplayLink` fallback
uses the same 30 FPS phase admission. No separate interval retry timer
submits frames. Two presentation requests at most may await Metal GPU feedback.
With **性能诊断** on, `present-driver` records the chosen path and
`present-driver-cadence` records a change in requested frequency.
`present-driver-targets` reports the callback target cadence. Real displayed
rate and distinct sources are still in `present-pacing` and come only from
actual present feedback. Core Animation can [vary callback frequency](https://developer.apple.com/documentation/quartzcore/cametaldisplaylink/preferredframeraterange)
according to device and system policies.

For one app process, run `python3 tools/ios_pacing_evidence.py log.txt`.
Mode comes only from the recorded preplay cap. The driver-target rate is not a
presented rate; actual p95/max are from deduplicated positive presentation
timestamps, with no cross-window interval and an explicit unavailable marker.
A rate of -1.0 is insufficient feedback, never a measured zero frame rate.
Low-copy-supply and fixed-cap shortfall labels are descriptive: use repeated
same-scene comparable windows before investigating scheduling causality.
PSO overlap unions demand/warm intervals inside the accepted guest Flip gap,
even if lines arrive out of order. Time overlap alone does not prove a stall's
cause; limits and sub-threshold durations can hide work.

### B27 foreground audio diagnostics (Air recovery)
With existing GOW3_AUDIO_STATS=1, source-window separates real and filled
writes and includes a monotonic/uptime bracket. Source-sums reports API
kind and whole-call wall vs CPU, locks, conversion, pacing and enqueue.
Oversleep is included in pace. Non-CPU time can be waits or scheduling.
Return totals are asynchronously sampled per port and epoch; they are not
a measure of audibility. No PCM logging, buffer size, cadence or QoS change.
This Air reconstruction is not the original Mini commit.

In Play, use **图形设置 → 掉音诊断**, then start the game. This control
is independent of performance diagnostics, defaults off on a clean install
and only enables numeric logs. Explicit on/off supersedes a developer
GOW3_AUDIO_STATS launch or env.txt value for that Play session. Rejected
writes log the scene and output gate once for each port/epoch/generation.
These counters do not alter PCM, routing, or timing policy.
