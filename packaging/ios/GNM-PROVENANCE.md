# iPhone GNM worker diagnostic A/B (local only)

Do not mix with UB snapshots, VideoOut scheduling, PSO warming, or quality
changes. Same signed diagnostic, iPhone, opening assets, 720p 2×, cold PSO,
fresh replay argument, and valid 720-draw result with 38 battle ACKs.

Both arms use process env `G3_METAL_STATS=1` and `G3_GNM_CPU_PROVENANCE=1`.
Only arm B adds `G3_GNM_QOS_USER_INITIATED=1`. These are not env.txt flags.
Normal builds lack the experiment. Diagnostic QoS is unchanged unless both
flags are on. No guest priority, realtime, synchronization or system changes.

One summary per 60 completed jobs. Queue and worker QoS and thread
priority/policy are sampled, not P/E core placement or clock frequency.
Queue timing includes dispatch admission. Non-CPU work time is wall minus
thread CPU; sleep, blocking, preemption and measurement overhead can all
contribute. Jobs are not outputs and CPU/wall statistics do not add to GPU
or other wait metrics. Preserve and reject any replay abort.

For a separate sample, not an A/B result, verify this exact GOW3 PID and wait
for the heavy battle. Local xctrace help verifies this scoped syntax:
`xcrun xctrace record --template 'Time Profiler' --device "$UDID" --attach "$PID" --time-limit 12s --output "$NEW_TRACE"`.
Never record all processes or change trust/privacy settings automatically.

## C1: separate observation only

On the exact pinned compact pack and guest shader bank, append
`--g3-first-battle-calibrate-signature-v1` to the normal fresh replay token.
Do not pair with UB or a scheduler arm; the app declines C1 when those flags
are present. It records the first large DCB after the existing movie and
skip ACK, exact volume kernel and exact D2 queued/feedback-success flights,
and bound transfer after existing synchronous readback and guest writeback.
Candidate and tested D2 draw must be at most 120 output ordinals apart;
missing, wrongly ordered or backgrounded evidence stays inconclusive. The
first original replay abort can still occur while C1 observes; C1 never arms
new input, chooses a battle anchor, or reports FPS. Confirm more than one
valid observation before proposing a new gameplay replay policy.
