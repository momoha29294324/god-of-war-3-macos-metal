# iPhone dropout timeline (bench)

Enable the existing pre-play 掉音诊断 switch. It starts a utility-queue
drain. Off at fresh launch: no timer, no new timestamps or event records.
No PCM is read by this trace, copied, changed or written to logs. The existing
guest period, Apple AudioQueue and output are unmodified. Enabled instrumentation
can add a small cost; no I/O, allocation or blocking is done in event producers.

Each event has uptime (CLOCK_UPTIME_RAW nanoseconds, comparable to present
and PSO anchors), output epoch, port and batch. No guest symbols/addresses or
thread identifiers are saved. The first-batch sample is emitted once per
batch producer at most every 250 ms, only with a same-epoch prior API return
on that producer thread. Other producer anomaly kinds are separately
throttled per port. The one-attempt 48-slot queue can drop an event; the
utility drain prints explicit dropped count. Callback samples need not be
uniquely linked to a batch (batch=0). Treat callback interval as a delivery
interval, not a measurement of sound at the speaker.

Event payload a/b/c:
- first-batch: previous API return uptime, outside-API wall ns, outside-API CPU ns.
- already-late: lateness on arrival ns, period ns, zero. The phase does not imply an oversleep.
- deadline-rebase: lateness on arrival ns, period ns, zero; cold-start reset excluded.
- oversleep: wake after the existing future deadline ns, period ns, actual sleep-path wall ns.
- low-water: observed queued bytes before the existing fill check, bytes for one buffer, zero.
- callback-gap: adjacent return gap ns greater than 3 periods, expected source period ns,
  snapshot bytes after returning this buffer. A gap alone is not an underrun.

The old 5-second reporting remains the source for real versus filler totals.
This new time series distinguishes frontend scheduling/late stream production
from device return delay; it cannot identify off-CPU preemption versus a
guest-side wait, or prove a causal CPU/GPU path. First-batch is a sample, not
a count of all late submissions. No peak capture is enabled.
