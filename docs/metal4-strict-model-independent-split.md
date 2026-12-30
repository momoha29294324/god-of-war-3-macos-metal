# Strict Play: model-independent pass split

## Current Play defaults

Mac Play sets `DM_NVN_PASS_SPLIT=128` before Replay reads the setting. iPhone Play keeps 64. An explicit launch value still takes precedence, including 0 to disable long-pass splitting. This threshold controls when an idle queue can justify storing and reopening a render pass. Ordinary segment submission still uses 64 draws and a busy limit of one. Neither setting depends on the device name.

The [M2 Air measurements](main-fps-ledger.md) include separate runs with both thresholds. Queue depth and query waits varied between runs. See the [VideoOut experiments](metal4-battle-ab.md) for the independent copy and draw ordering changes.

## Earlier shared default

Starting point `0e404ba`. Normal Play launchers for both Mac and iPhone now install the same `DM_NVN_PASS_SPLIT=64` default via the parameterless `g3InstallNativePlayPassDefault()` in `packaging/ios/NativePlayDefaults.h`, before Replay can first read nxnative's cached setting. No model/family identity is read by this function. Removed the Mac Play launcher equality check against Apple M2. The existing M2 effective default remains 64; other normal Mac Play hosts now take the same default. Settings already supplied at launch are not replaced, including `0` (explicitly disables this split threshold) and `256`. The non-Play probes, generic hardware-capability gates, cutoff counter, storage policy, PSO and telemetry are unchanged. No claim about performance on other Macs.

Source audit found no model-name literal matching in first-party iOS renderer/Play launcher tuning after the edit. The Metal device's name is still logged and participates in PSO binary compatibility identity; neither use selects the split policy. GPU feature detection and measured memory/working-set budgets remain independent of this setting. The native Play helper test runs the actual vendored cached split reader in fresh processes with no override, `0` and `256`, then verifies a late environment change does not affect the cached result.

Verification on Mini: complete native arm64 links. Mac strict Play SHA-256 `a36eb32bdd9820757fa6a951fab94472fcdf9dd5d595c4587f031422a43d90cf`; unsigned iPhoneOS Play SHA-256 `2dd1df4c3a0927fa5668daa8afcb62b94a562f2cbc0edb814d9357322d8f163f`, byte-identical to the previous strict build. The ordinary Mini run without tuning overrides recorded actual launcher/vendor split **64/64**; fixed 720p/2× first-battle window completed 720 new, 720 changed, no generated or errors, 58.553 new renders/s. Workload/input reference tolerance was not met, so this is a functionality smoke and not a claimed FPS change. No other device or phone tested. Raw build/test logs: `$GOW3_BATTLE_ROOT/strict-model-independent-split-20261224`. Official main `31388ea` unchanged.
