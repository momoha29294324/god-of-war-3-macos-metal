# GOW3 iOS error panel: scope and validation

Runtime stop is terminal once guest boot has unwound. No production drawing,
shader, query, compute or memory dependency is treated as safe to skip.
A recoverable producer must own a paused operation and supply a valid resume
callback. No recovery is inferred from a label. Choosing a new image after a
preflight error remains a separate launcher action.

Copy places only the report on the pasteboard. Export shares a snapshot of the current
Documents/log.txt using the native iOS share sheet (including Save to Files).
The app never sends automatically, and removes its temp copy after the share sheet closes. Report includes build, allowlisted host reason and, for
rejected shader layouts, stage/program IDs and known cause. Unknown host
strings do not become public error details.

Air validation: App.m, Screen.m and MobileLog.c compiled for arm64 iOS 26.
test_ios_mobile_log.py covers redaction, first failure per stage, reset and
bounded buffer; test_ios_geometry_diagnostics.py covers classification.
ios_error_panel_sim.m is a standalone UIKit app, not linked into the game.
The fixture checks that a runtime stop adds a panel to the existing
view without presenting a system alert, including after copy feedback.
It taps the copy and export buttons and verifies the complete report on
the pasteboard and the current log in the temporary export file. It checks
snapshot isolation, cancellation, panel restoration and a missing log.
The share sheet opens only on request. Preflight failures still use a native alert.
No changes to game saves, assets, cache or physical
device were required. No physical game/IPA regression or FPS claim.

## App log and the native crash report

Like nxnative's iOS entry point, GOW3 keeps Documents/log.txt and
Documents/log.prev.txt (previous launch). GOW3 forwards
known stdout/stderr categories, not raw text. An uncaught Objective-C
exception adds a fixed, best-effort marker if the logger is available and
not busy. The app chains the prior exception handler. Native faults can
add a fixed signal marker before normal system crash handling. The next
launch carries the previous signal into the shareable log. MetricKit can
later add a filtered, image-relative stack from the crashing thread. See
[device log coverage and limitations](../docs/ios-device-log.md#native-crashes-and-metalfx).
