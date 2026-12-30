# iPhone Build 25: captured Metal 4 PSO seed update

The Play capture from the owner-provided compact opening session contains 261
render and 3 compute descriptor lines. It is from Build 25, the 30-presentation
cap with automatic drawable sizing, and paired shader set `2c5209` (shader ID
`d27598ef651e58023313709079b150fe96fd984087eebe9082473d6a30096328`).
The release Pair and graphics image were checked before accepting any row.
The updater validated actual Metal exports, stage, descriptor and identity.

Keep all 272 prior rows in order. Add 13 unique render descriptors, for a total
of 281 render + 4 compute descriptors. Do not infer any row from log counts or
binary archives. This runtime session does not certify full game coverage.

## Timing notes (same capture's log)

- Through guest flips 6000, 8400, and 9300, max guest intervals were 918, 834,
  and 977 ms. Submit-thread pipeline work in the same 300-flip groups was
  1,265, 1,629, and 1,472 ms respectively. Those are group totals, not one
  compile per long frame or matched per-frame durations.
- Through flips 6300, 7200, 9000 and 9600 the guest interval p95 was
  39.56, 39.16, 42.72 and 40.67 ms although submit PSO time in those groups
  was only 0.0, 0.0, 0.4 and 0.0 ms. Recent worker CPU samples were
  22.79, 24.82, 31.15 and 16.19 ms/job; sampled replay GPU time
  15.75, 17.56, 19.90 and 13.65 ms per output. These shorter windows
  must not be summed into the longer guest interval or treated as a GPU max.
- Drawable blit GPU p95 was 0.61–1.01 ms in the later recorded samples, but
  that does not measure main queue deferral, CPU present eligibility, or
  actual display cadence. The log does not establish what FPS the screen
  displayed; thermal snapshots through these groups were nominal.
- The seed can reduce first encounters from known static recipes. It does
  not establish stable 30 FPS, or identify the precise source of remaining
  pacing gaps. Compare the same phone, path and settings with cold and
  warm caches; record actual presented timestamps next to guest flip and
  submit/present timings. The startup code should not count a 30 cap as
  30 confirmed displays per second.
