# iPhone combat phase diagnostics (local, opt-in)

Use a signed **local diagnostic** build. The existing fresh replay launch
argument is required. Add exact process environment `G3_METAL_PHASE_STATS=1`
(`env.txt` is not accepted for this flag). Normal builds omit instrumentation.
It does not change cache budget, quality, PSO persistence, waits or QoS.
Do not mix this first profiling run with QoS, VideoOut async, C1 or UB.
The already running uninstrumented Uniform comparison remains separate.

The serial GNM job owns counters. Successful newly updated VideoOut frames
trigger publication after each 60 fresh frames; unchanged guest flip ordinals
do not increment this window. A job overlapping the boundary is attributed
to the next window by its completion, not split; do not assume exact per-draw
correspondence to an output. CPU per 1,000 draw callbacks uses whole GNM worker
thread CPU for that window, including non-draw work; the denominator counts
successful non-compute callbacks. GPU times and CPU wall/sampled phases are
not additive. Do not treat zero denominator as zero rendering cost.

Every 16th GNM job samples every 16th eligible invocation by phase, up to 24
per phase per sampled job. Report observed sample count and elapsed sum only,
not a scaled estimate. Layout and bind scope timings are inclusive; narrower
copy/read/detile/PSO intervals may overlap. PSO condition wait is wall time;
others are thread CPU. Background/launcher work is not counted. Profiling
introduces overhead; do not use a run with this flag in a production FPS claim.

Material metrics cover the CPU-uploaded cacheable branch in Material.inc,
not pre-existing render-target views, depth resolves, special linear data
planes, or the GPU's memory bandwidth. Count a stale resident only when
cache lookup returns a texture and its existing physical coherence check
fails. An absent formerly enrolled descriptor is observed absence, not
by itself a proof of eviction cause. NSCache callback count is separately
observed, aggregate and unassociated with descriptor IDs. A 512-slot exact
32-byte descriptor+mapping-generation history counts same-identity uploads;
collision, eviction from history or mapping-generation change may undercount.
Repeated identity does not establish identical texel content. Upload payload
is visible texels/blocks passed to replaceRegion, not live allocation size or
tile padding. Arena requested/padded/page allocations are separate from
snapshot read and zero-fill bytes. Uniform probe bytes are requested, not
actual memcmp bandwidth (comparison may have terminated early).

## Paired observer-cost test on the same signed Build 17

D0 uses only the original fresh replay token and `G3_METAL_STATS=1`. D1
adds only process env `G3_METAL_PHASE_STATS=1`. No C1/UB launch flags, QoS
toggles, Instruments, device setting changes or PSO warming in either arm.
Pairing and the same user's exact official app/artifact are checked once by
the device operator. Use the same cooldown and record opening power/phase,
thermal values, output anchor and battle ACKs as covariates, not gates that
would make a failing A/B pass. Run off/on then on/off if outcomes differ;
turn order matters because the validated no-UB Build 15 control already
spanned ~10.17–14.27 FPS despite the same nominal scope. 720 actual newly
drawn outputs, 38 battle ACKs and no generated frames are required. Report
invalid early transitions separately. Compare median/outer frame intervals
and wall-window FPS; report observer overhead only where repeatable against
the control variance. Even a completed D1 run is a diagnostic profile only.
