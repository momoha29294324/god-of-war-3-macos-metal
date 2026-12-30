# iOS late supply: guest wait observation
Use the existing opt-in 掉音诊断 switch. No new switch, changes to normal queue,
audio buffer, gain, samples, deadlines, or callback. The drain running off
the audio thread writes only numeric data. The default path does not read
new clocks, take new locks, or allocate.
After a successful AudioOut batch the calling thread may measure up to 16
calls to the already-existing host mutex (including timed), condition, blocked semaphore,
guest sleep and equeue paths. Equeue covers the host wait loop; it does
not distinguish user, VideoOut or GNM deliveries. Nesting counts the outer
covered call only. If the
same thread enters another batch over 10 ms after the previous return
(same epoch), report the covered call with most off-CPU time, of at least 1 ms
off CPU, provided it fits entirely between the two endpoints. Limit the
new late reports to one per 250 ms per producer thread. A prior eligible
gap can suppress a subsequent larger gap in that interval. This is a
measurement, not a claim that the measured call caused the entire gap.
Knowingly incomplete windows get a separate record, and ring contention
is governed by the existing dropped counter. When there is no qualifying
covered wait, the result is unknown; no other unobserved guest paths,
scheduler preemption, page faults or I/O are inferred. Caller is always
unknown in this patch; no native addresses are substituted for guest
callers. Epoch changes and invalid intervening calls prevent attribution.
For a matched record, start is the uptime at the host call, and wallNs
and cpuNs cover that call. For unknown, start is 0 and those durations
cover the full observed gap, not an identified wait. Incomplete has no
durations. All join with the existing first-batch event by epoch and
batch; either sampled event may be absent independently.
