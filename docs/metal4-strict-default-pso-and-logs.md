# Strict Play: default PSO binary archive and scoped nxnative aggregates

Strict branch only, based on `8cc41ab`. Official Mac `main@31388ea` remains untouched. The ring and its startup/resource fallback were **not** modified.

## Archive switch and resource limits

This checkpoint enabled normal Mac Play to request its own device-local Metal binary archive without a flag, matching iPhone's existing default. The former Mac-only environment key used at this checkpoint has since been removed from strict source. Current policy is the common `G3_PSO_ARCHIVE=0/1` key, default-on for normal Play and default-off for benchmarking/probes. Refer to the [current PSO policy](metal4-shared-pso-cache.md); the measured evidence below is historical.

Mac's receipt-verified namespace remains `Caches/GOW3Metal4/mac-metal4-pso-v1`, segregated by device, registry, device architecture, actual shader libraries, OS/driver build, SDK, compiler and descriptor ABI. No copying binary archives between hosts. Busy/unsupported/mismatched/corrupt archives never replace actual compiler correctness; the existing lock, receipt-validation and ordinary compile fallback remain. Existing limits cap entries at 24 per epoch, two pending epochs, a maximum of 12 archive files, 24 MiB per file and 96 MiB of retained binaries. No gesture to precompile all states or import external binary caches.

## Logs and exact measurement scopes

The comparison basis is nxnative `fc8334db` (`dm/gfx/nvn/hle_nvn.c:2119,2160–2174,2236–2255,2993–3009`; `nvn_mtl.m:20753–20761,20891–20902,12095–12101`): periodic timing/PSO/activity default, per-frame rows and expensive call/PSO-wait diagnostics are opt-in. Mac and iPhone use shared aggregates for corresponding real observations:

- 300 actual guest Flip requests per window: guest Flip interval quantiles and count above the chosen interval target, not physical presentation or proof of novel rendering.
- 300-flip bucket for actual submit-thread pipeline lookup/build time, nonempty binary archive hits/misses and compute build counts/time.
- Counts and duration of real completed CPU result-fence waits (no timer for already completed fences; timed after a positive pending test). Still no per-draw logs by default. Per-stage typed shader/binding errors are still emitted on actual failure; successful iPhone draws no longer reset a diagnostic TLS record. Explicit verbose stats recognize exactly `1`; bounded compute probe messages use that flag.
- 600 real successful actual drawable GPU feedback samples (not whole-frame GPU duration). Supported Darwin task activity only at report interval, energy/GPU task counters only when they actually advance, and iPhone's real thermal reading remains in its OS adapter.
- No synthetic unchanged metrics (whole-frame duration, NVN submit-present workload, energy/sensor estimates, GPU workload based on scanout only). nxnative's default longframe GPU row requires matched whole-frame and GPU work/PSO/texture data; this project does not yet attest that correspondence, so it was deliberately not copied. No default per-Flip rows, exhaustive counter collection or sampling of each guest call.

## Mini evidence

- Normal, **no PSO flag**, actual isolated Mac Play cache cold→new-process warm: opened zero files with capture available, then opened one valid own archive and reported two render archive hits by Flip 300. Each early run ended normally at 660 flips; temporary cache including trust and stage files used 144 KiB. Final 1320-Flip startup smoke reused that cache, reported the real 300-Flip rows and a successful 600 samples of drawable command GPU feedback; isolated longer cache occupied 7.2 MiB, within existing limits. This is not a game-performance comparison.
- Actual Metal fixture with isolated temporary caches: unflagged cold captured two PSOs and saved one archive; new unflagged warm process got 1 render + 1 compute hit with the ordinary compiler set to fail, no new captures. Both exact rendered bytes and compute output matched. Explicit 0, invalid, unflagged benchmark, old explicit 1 benchmark override, corrupt, busy, symlink/blocked, different shader bytes and different OS namespace cases passed. Timing fixture checked both host log sinks, three interval windows, generation reset, exact PSO counters, a timed actual-wait aggregate sample, and filtering invalid presentation feedback; production routine logs real waits only.
- Final native ARM64 full links: Mac `01f357dff1f9b125f3647e82632bed5f440b0f873b966acf9644bd9c939a1271`; unsigned iPhoneOS `adc0f2878ef3d0a0ee54b340c1c11a4c6e70cf99a46553c9a1f2bdc878ee4a2d`. No iPhone installation, FPS or lifecycle claim. Raw evidence on Mini: `$GOW3_BATTLE_ROOT/strict-default-pso-20261224`.
