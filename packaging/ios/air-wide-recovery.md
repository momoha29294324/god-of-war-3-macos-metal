# Native aspect ratio on Apple Silicon

iOS Play and the Mac Metal 4 replay share a live camera projection.
The game takes the landscape aspect of the current viewport, limited to
4:3 through 21:9. Wider screens add horizontal field of view (Hor+).
Taller screens add vertical field of view (Vert+). The 720p and 540p
settings select the original 16:9 base before either axis expands.
Manual output width controls presentation separately from game resolution.

Both hosts compile the same display operands and camera sites offline.
At startup the loader binds dimensions in the private mapped image, leaving
the packaged profiles unchanged. The logical VideoOut and CPU readback
layout stay fixed. A frame boundary publishes the new projection and adjusts
the scene preset. Each camera function samples aspect and focal scale together.
The final display pass samples the complete surface, including when a custom
scene keeps its original pixel dimensions.

## Local diagnostic paths

Set these environment variables outside Git before running the relevant tools.
Use canonical absolute paths. The Gaia tools require a mounted external volume.

- `GOW3_GAME_ROOT` points to the game directory containing `_build` and
  `_wide-air-recovery`. Only isolated test directories are accepted.
- `GOW3_AIR_CHECKPOINT` points to the pinned test run's
  `User/savedata/1/CUSA01740` directory. Its run receipt and file hashes
  must match. Never use a player's live save.
- `GOW3_BATTLE_ROOT` points to the Mac reference logs and `battle*` directories.
  The ledger also accepts an explicit `--root`.
- `GOW3_PS4_NATIVE_REF` optionally selects the reference source checkout for
  verifying the vendored tiler extracts.

## Historical diagnostics

The isolated Mac targets retain their fixed profiles and checkpoint gates.
The Hor+ title audit checks the scene dimensions for three selected fragment
aliases using the shared per-function AUX layout. It never writes dimensions
itself. The old raw-word logs cannot satisfy this check.

The run records below describe earlier, individually pinned builds. A new
game run needs a matching graphics package with the current AUX catalog and
a newly verified host. Compiling the profiles does not qualify them for release.

Run `python3 -m unittest discover -s tests -p 'test_air*.py'` on Apple Silicon
to check both renderer configurations and the offline fixtures.

### Air native one-shot (isolated, no window or sound)

The sealed 1560-only ARM64 host linked 37 authenticated AOT objects and the
local stock shader library `b190249a2654be30028920a1bd86ef45f2574fd26a571bf5448d4fad3f140fa2`.
Host `058a853054ed0494b5397a7a9e85b21592755d549929ab42d7202e0ef42b1b46`,
source `ee358e4`, ran once; it prepared Metal 4 and allocated three 1560×720
VideoOut targets (pitch 1664), without modifying any input. It stopped at
`scePadInit` (libScePad import 220) before any accepted draw or flip.
No pixel result and no scene progression were recorded. The raw receipt and
link command are retained alongside private local test output on the external test volume.
The local ROM header contains 3928 index entries; its exact index SHA checks are
unchanged. A first preflight rejected an incorrect expected count without
launching the executable; the one guest run took 1.494 s.

The follow-up link `--virtual-pad` uses only the existing Play ABI's neutral
virtual state and controller capabilities. It never probes host controllers
or sends input/actions. Output writes use the existing protected guest mapping
path; a closed handle cannot be reopened in this single-run lab, and vibration
and unrecognized imports remain unsupported. The known graphics gate still
checks the original libraries/functions, 1560 backing and 16-byte stock binding,
then compares every pixel against the nonzero pre-draw sentinel and exact
zero post-draw output only after ordered completion. No follow-up run is
authorized by building this alternative. If an unrelated unsupported import
wins before the draw, that is a stop, not permission to emulate additional
services. A passed rectangle would still not validate depth/resolve/first
battle, 18:9 rendering, iPhone or extended story.

**Air follow-up acceptance:** host
`45234778aecad69b6caf45868cb8c1ed962497436c5b9da915fbb8cc1e322246`
with the neutral pad ran once in 1.622 s. The 1560×720 target (registered pitch
1664) had exactly 1,123,200 verified nonzero pixels before the stock rectangle.
After a real Load/Store draw and an ordered Metal drain/readback, all 1,123,200
pixels were exact zero; 0 unchanged and 0 other. Three targets, one draw,
zero flips, inputs unchanged, no unsupported import observed before the
intentional stop. This validates only the first native color-only rectangle,
and says nothing about the subsequent depth, half-size or resolve path or
playability. Receipt: `offscreen1560-virtual-pad-first/receipt.json` in the
external local recovery work area.

### Next boundary, offline only

`--next-boundary` is a separate host: it accepts the same real first 1560
rectangle only after the full ordered sentinel check; it then records one
read-only candidate before the next draw/compute admission and returns a hard
stop (no second draw, no flip). Direct compute program and group identity and
draw color/color2, depth/stencil read and write bases, pitch/extent, raw
controls, shader identities and current VM generation remain separate fields.
The CPU classification fixture never makes a packet executable. A geometry
match, equal guest addresses, a sample-count match, or the fact a kernel is
known is not a valid writer lease. The only proven completed write in this
host is slot 0 from the color-only rectangle. Before admitting any candidate
depth, half-color, dual-color or resolve packet, pin its independently
registered allocation (format, tile, samples and complete range), record the
producer's completed GPU writer identity and interval, and verify the consumer
reads that same current generation before later alias/release. A first sync,
DMA or unsupported guest call can still stop before a candidate; it must not
be bypassed. The 1440 host does not inherit 1560's shader or extent assertions.

### Qualified opening route collection

A separately compiled runtime with `G3_AIR_OPENING_ROUTE_TRACE=1`, also
requiring `G3_AIR_OPENING_ROUTE_TRACE=exact-positive-local-reads` in the isolated
host environment, logs only sanitized original /app0 EXEC/ENGLISH members and
positive production read results (full package path, offset, count and exact
logical length). Trace emission is bounded and an overflow voids the recipe.
The ARM64 path-filter fixture and four route tests passed. To create an Air
extension, first use a qualified checkpoint or genuinely reach the sea-horse
dodge tutorial on the full locally owned image, preserve a separately verified
scene anchor, and match the positive ambient read after that anchor.
Only then run the local packer on the resulting manifest against the original
compact base; all original member bytes must survive unchanged. No known Air
checkpoint or qualifying route receipt was recovered and no new game image
was produced.

**Next-boundary run:** Air host
`e572500582aef72a2f5442c0ad093f1282f878fb202f940d6584824ab8fe897c`
ran exactly once for 1.570 s; inputs unchanged. The first stock rectangle
again returned all 1,123,200 expected pixels after Metal drain (1 draw,
0 flips, 3 targets). No later draw/compute metadata was reached. The raw log
records `GNM worker stopped: GNM EVENT_WRITE_EOP` and
`Air wide flip rejected; no presentation`; the harness exited 5 as the
requested second metadata was absent. No AJM stop was observed. That host
intentionally has neither a release callback nor a flip callback. At opcode
0x47 the stock dispatcher can reject length/encoding or a failed release:
the current log does not distinguish those subcases or prove a specific
EOP target. A later distinct plan must first observe the exact EOP fields and
flip ordering, or use proven stock ordered end-of-pipe/consumer semantics in
a sterile offscreen sink. No synthesized label write, flip acknowledgment,
or additional rendering is justified by the present trace.

The follow-up EOP audit is offline-linked only. It taps the production 0x47
switch after packet bounds parsing; the typed decoder inspects no truncated
or non-0x47 payload and preserves the existing handler's source/interrupt
gate. The flip callback remains rejected and the EOP still cannot write an
acknowledgment. Up to eight typed EOP/flip observations share a local sequence
and record VM generation plus whether the first draw already completed,
without guest address/value or guest-memory writes. Sequence records observer
arrival, not GPU happens-before. ARM64 negative and positive decoder cases
passed. The existing three Air depth/shadow first-battle logs had no positive
ROMFS trace enabled. A separate small synthetic DMROMFS was read through the
actual ARM64 ImageFS code: exact two positive read records appeared in order;
missing, EOF, stale file descriptor and disabled logging produced none.
This proves the collection plumbing, not any later gameplay route.

**EOP audit run:** sealed host
`db57b5d9819362e3c3ddd98afc263246a9f395ac3b401f64c0d8eded75f49e30`
ran once (1.626 s) with unchanged inputs. Again one drained stock draw,
1,123,200 exact expected pixels, three targets and zero flips. Observation
sequence 1 was a complete six-DWORD 0x47 EOP (event 4, event index 5, data
source 1, interrupt 2; stock release shape valid; address present and
eight-byte aligned), after the draw had drained, VM generation 18.
Sequence 2 was a flip request for slot -1, mode 1, same generation and
drained state. Neither event was acknowledged. No second draw or compute
was dispatched or observed; the harness reported the expected blocked
metadata boundary. This resolves the packet shape and observer-arrival
order, not a GPU presentation dependency or permission to emulate a
write/flip. The private result directory is `offscreen1560-eop-audit-first`.

**Ordered-action eligibility, offline only.** Stock `finish_event` decodes
the observed source-1 EOP; the Metal replay's `afterGPU` action is the actual
ordered publisher. Its four-byte store uses the guest backing, then raises
the registered EOP event. The audit now checks the exact received shape,
active port, first draw completion and same even VM generation. It checks
the current locked VMA of the four-byte destination for write permission and
physical overlap with all three registered scanout ranges, and logs only a
classification. Even a valid disjoint mapped VMA is still unproven as a
label allocation; the lab does not publish to it. A safe follow-up must
authenticate the label's actual allocation/provenance and bind the eventual
stock write to that same lease under the VM lock, not follow a recycled VA.

Stock blank flip is an actual queued VideoOut operation: the scanout callback
encodes a color clear into its output, completes that work, then the paced
queue updates status and posts the event. A valid `handle=1, slot=-1, mode=1`
and matched draw generation is not enough to publish a flip. The current
headless sink deliberately has no paced blank-output callback, so it keeps
rejecting the request instead of returning a fake success or emitting an
event at submit time. The following work would require a separately
authorized isolated stock blank output plus ordered completion, with no
physical screen callbacks. This batch adds only eligibility receipts and
cannot change the previously verified first rectangle or admit a second.

**EOP destination proof run:** host
`236befdfe6dc654ad897e71d4eb5136143f97df6399e9f8b7e0caa23e8ccabee`
ran once in 1.317 s; first native rectangle again passed every one of the
1,123,200 expected pixels, with one draw, three targets, zero flips and
unchanged inputs. Observation 1 was the EOP after drain, active port, writer
generation 18 matched: label proof 5 (the exact four-byte destination was
mapped and writable, with no physical overlap with any of the three
registered scanout slots; allocation purpose remains unproven). Observation
2 was the same-generation slot -1/mode 1 flip, which matched the stock blank
request ABI. Neither was acknowledged; no second draw/compute was reached.
This removes an invalid VMA or scanout alias as the reason to reject this
observed EOP, but does not establish allocation ownership or a blank output
completion. Raw receipt stays external in `offscreen1560-eop-provenance-first`.

**Offline ownership review:** the direct allocation table only preserves
physical start, size, memory type and occupancy, and each VMA preserves
mapping kind, permissions and physical offset. Neither records a graphics
label owner; the stock pending-label table observes consumer ordering but
does not establish allocation ownership. The actual audit did not retain an
address and no separately authenticated guest label allocation/registration
was found. A dynamic ticket from this evidence alone would certify the
identity of a writable mapping, not the intended producer/owner. A future
safe write would require a guest allocator/call-site or authentic label
registration receipt that identifies the specific four-byte cell and pins its
lifetime under the same VM lock used by the eventual stock release.

The stock no-source branch in `-[G3Screen scanout:deadline:error:]` really
encodes Metal `Clear/Store`, but there is no separately callable headless
clear-and-completion helper. The stock method obtains its output from
`_video` or a ring picture, retains the real submission resources, then
invokes `g3_host_frame` on Mac. The lab currently rejects that presentation
callback. A future distinct implementation could factor the same no-source
encoder path onto separate offscreen output, drain and verify it, and only
then connect it to the stock paced completion path. It would need separate
authorization and verification. No speculative write or flip acknowledgment
was added after this review.

**Stock blank encoder extraction (offline).** The no-source branch now
invokes the identical pass recorder shared with an independently linked
`--blank-proof` host. Attachment, default clear color, Load/Store, encoder
ordering and failure cleanup are unchanged in production; normal resource
retention, submission, pacing and publication remain at the original sites.
Three source parity checks verified those properties. The standalone branch
requires an explicit runtime opt-in before Metal setup, selects a distinct
1560×720 shared BGRA8 output, and compares a verified nonzero pre-clear
sentinel against every pixel after the stock synchronous Metal feedback.
It bypasses guest boot entirely, cannot acknowledge a flip or label, and
never publishes to a display callback or guest VideoOut counter. The
ordinary rectangle runner rejects this variant. It was linked offline only;
no actual clear result or blank flip completion has been observed.

**Standalone stock blank accepted on Air.** Sealed ARM64 host
`5299bb57da30e09decf5b64ddc1b14fc05a032b642a5f5800375f840b4210046`
started once and exited 0 after 1.087 s. Stock guest/display library and
full local image identities remained unchanged. The isolated 1560×720
BGRA8 texture had 1,123,200 verified nonzero pattern pixels before the
shared Clear/Store encoder. After ordered Metal feedback, all 1,123,200
were exact opaque black (alpha 255), zero unchanged. No guest boot,
VideoOut state, physical window, flip/label acknowledgment or guest
write. This validates the stock blank encoder and its completion/readback,
not a paced guest blank flip or the still-unproven EOP label ownership.
Private receipt: `offscreen1560-stock-blank-first/receipt.json`.

The owner-observation variant additionally cross-checks the exact four-byte
EOP target under the VMA lock against the live direct allocation table. It
logs mapping category, protection, number of covering original allocations
and a unique allocation's memory type, without reporting addresses, offsets
or the event value. Zero or multiple owners and generic allocation types
do not authenticate a dedicated label. The CPU fixture covers unallocated and
out-of-range cells, exact endpoint fit and ambiguous coverage. Neither a
guest write nor a blank flip is enabled by this batch.

**Actual owner observation:** sealed Air host
`770c34423988c432e2a96a809c4618dcc7f91e2b92d6a8fe107e18b1b58f3ee7`
ran once in 1.532 s. The first rectangle again passed all 1,123,200 pixels
at 1560×720; input identities were unchanged. With the registered writer
drained at generation 18, the exact EOP cell had a directly mapped writable
VMA (protection 0x33), and exactly one covering live direct allocation of
memory type 3. The type is not an authenticated graphics label suballocation;
the process has no evidence yet of its guest allocator owner or waiting
consumer. The next observed request was still slot -1/mode 1, not a submitted
flip. Both events remained unacknowledged, zero flips and no second draw.
Raw evidence remains external at `offscreen1560-eop-owner-first`.

Stock `sceGnmAddEqEvent` registers graphics event ID 0x40 on a guest
queue, not an EOP memory address; that subscription cannot authenticate the
type-3 suballocation. The collected Air traces stopped at 0x47 before any
consumer packet was retained. The offline consumer audit now reads only the
immediately following packet from the same validated replay span and reports
whether it is a complete `WAIT_REG_MEM` 0x3c whose exact address and stock
mask/comparator would consume the observed EOP value. It logs only a class,
never the address, mask or value; no indirect-buffer chase, VM write, event
or flip ACK. Even a positive match proves a real same-span consumer, not a
dedicated allocation owner. A negative may simply mean the consumer lives
in another submission or on the CPU. ARM64 positive and negative fixtures
cover the exact predicate, wrong VA/value, inversion, truncation and
different opcode. This variant was not launched.

**Actual immediate consumer audit:** host
`5268aad6b9ba12549b4f66a416ec285d7503615477b1f135d1b1edcd662ea95b`
ran once (5.897 s). All 1,123,200 stock first-rectangle pixels passed.
At the exact EOP, `wait_successor=0` (`G3AirWaitNone`): no following packet
in the current bounded replay span. This does not rule out a consumer on
another submission or CPU thread. EOP then blank request remained
unacknowledged, with zero flips and no second draw; all inputs unchanged.
Private receipt: `offscreen1560-eop-consumer-first/receipt.json`.

**Later enqueued consumer audit (not run).** The existing native submit
entry already validates and copies the DCB before returning to the guest.
Under the isolated audit flag, a bounded observer assigns ranks in the
existing serial queue's enqueue order and retains at most eight compact
WAIT candidates per copied DCB (maximum 2048 DWORDs scanned). It can compare
already-queued later DCBs and naturally accepted concurrent submissions
against the exact first EOP address/value at the same VM generation without
printing those guest fields. It does not inspect an indirect buffer through
its guest pointer, follow CPU wait state, accept a rejected submission,
execute a later packet, write a label, or ACK a flip. A missing receipt after
EOP stop means no later body was observable in this capture, not that no
consumer exists. The prior actual receipt has no same-span successor; no
subsequent raw buffer is available to reconstruct. Production retains its
existing after-GPU completion/write/event sequence. The ARM64 fixture checks
complete copies, truncated/malformed/oversize copies, and exact stock
comparison; no runtime validation or second packet acceptance is claimed.

The final later-ingress host from source
`20270d36d6adc90a5944f2ff62cc70f087138290` completed its offline ARM64 link.
Executable SHA-256:
`52616c4ecec9ffbe0e1530114a170c9cf2589f7c20ce3a7cc1ff3c45c03749c6`.
The receipt rechecks 37 AOT objects, next-boundary scope, and no run;
local `offscreen-link-eop-later-sealed/{link.json,commands.txt}`.
No GPU/game acceptance is claimed.

**Later-DCB live attempt:** final sealed host `52616c4e…` was invoked
once and reached the fixed 80-second process limit (80.06 s). The run log
was empty; no first-draw sentinel, EOP, accepted DCB, flip or terminal guest
stage was observed. Input identities were unchanged. A later consumer
was therefore unobservable in this attempt, not disproved. The data cannot
localize the startup delay or attribute it to the audit. No retry was made.
Raw receipt: `offscreen1560-eop-later-first/receipt.json`.

### Actual screenshot preparation (no runtime yet)

The 4:3 capture is opt-in and accepts only a genuinely newly rendered
1280×720 output after the current run records its qualified first-battle
anchor. Stock display sampling first renders the full 16:9 content at
1024×576. The stock GPU clear and a native byte-preserving copy place it
at y=96 in an independent 1024×768 texture, mirroring the stock App fit
geometry (not feeding 4:3 directly to the cropping shader). It requires
Metal feedback, 96 opaque-black rows above and below, exact same pixels in
the interior as the stock fit output, and nonblank content before a single
PNG may be written. Required silent/no-device route is not yet linked or
run. No scene screenshot is supplied here.

1680×720 (exact 21:9) is a distinct local source-only boot/patch/AOT
candidate from the authorized original retail profile, not an alias for
1560×720 (19.5:9). It needs its own registration and pitch evidence,
real rendered content, and resolve/depth checks; no 21:9 screenshot exists
from this candidate.

**Air screenshot attempt:** sealed original-graphics host `c782feb3…`
ran once. It reached the preset 4,005 output limit and ended after 201.29 s
(4,004 guest flips). The controlled route never reported a confirmed
first-battle anchor; the offscreen screenshot guard produced no PNG and
did not exercise the 4:3 readback. Original input identities were unchanged;
there was no physical display or audio output device. No retry was made.
Private receipt: `capture43-real-first/capture43-receipt.json`.

Alternate scene capture is opt-in and separate from the battle gate. It
requires actual acknowledged intro progression plus three consecutive
60-output native geometry windows, each averaging at least 100 draws and
positive folded clears; the separate frame gate still requires an actual
new scanout, nonblank stock fit readback and exact black borders. This is
an in-engine candidate, not a claim that the scene is first battle. Any
result still needs inspection to rule out menu/overlay content before
sharing. No alternate live run has been made.

The 1680×720 offline witness completed 37 O3 ARM64 objects, reusing 33
only where the 1560 generated source and prior object hashes matched; four
were recompiled. Registration-only binary SHA-256
`4f58e60497ee1b52e91ad87bbd96d0f6e5ae706d0f5ca53ae2002aabcb72f534`,
external `linked1680-registration-sealed`. It has no renderer.
Pitch 1792 is the expected registration predicate, not yet a guest receipt.
No native 21:9 rendered content has been observed.

The exact 1680×720 CPU-only witness then ran once (1.609 s): three
disjoint registered backings, pitch 1792, 5,505,024 bytes each, with zero
GPU textures/draws/flips and unchanged inputs. Registration alone cannot
validate native scene pixels. The stock dual-color gate currently accepts
pitch equal to direct descriptor width for the ordinary profile (the only
explicit padding exception is 960×540); the already proven 1792 tile-10
VideoOut pitch cannot be copied to the different 2x tile-14 half/resolve or
depth surfaces. A 1680 scene still needs those exact writer/reader receipts
and genuine ordered guest lifecycle, plus actual content.

The distinct early-engine 4:3 attempt reached a verified geometry anchor
2280 and then stopped at guest flip 2287 after 107.948 s with
`Air stock 4:3 capture rejected`; neither the stock fit success marker nor
a PNG was emitted. Inputs remained unchanged. The old helper collapsed
all failures to nil, so the log does not prove any precise substage.
The new lab-only receipt separates source, texture allocation, Metal encode
and feedback, blank/copy encoders, both readbacks and exact pixel gates
without weakening any checks. An ARM64 CPU fixture validated byte mismatch,
bar corruption, dim/blank and positive cases. A separated synthetic source
entry is available to exercise the same renderer and readback without
guest boot or PNG, only upon a later explicit GPU authorization.

**Non-game 4:3 GPU fixture:** sealed `54eb813b…` ran once, 5.127 s,
exit 0. A synthetic in-memory 1280×720 BGRA8 texture passed the genuine
stock Metal display sampling, ordered composition and readback with
1024×576 content, 96+96 black rows, and all 589,824 interior pixels
nonblack and exactly equal to the stock fit intermediate. No guest boot,
PNG, playback, or visible window; input identities unchanged. This excludes
a universal failure of the GPU composition helper for its proven source
contract. It does not diagnose the earlier live source rejection or yield
a screenshot; any future live attempt must expose its exact rejection
stage instead of weakening qualification.

After the disk guard recovered (38.43 GiB free), the stage-instrumented
real-scene host `54eb813b…` was invoked once in its engine mode, not in
fixture mode. It reached 4,005 guest flips and `End of bounded run` in
141.383 s. Only the first intro input was observed (target 1082, actual
1116); the required opening/scene anchor never arrived. Consequently the
new helper was never called: no phase rejection, success marker, or PNG.
Original input identities did not change. This is a separate route-gate
result, not a diagnosis of the earlier helper nil. No retry.

### Recovered test-only stock Gaia checkpoint

The actual original 2c5209 pad-audit host `70d8450f…` positively reached
first battle (anchor 3110) and created AUTOSAVE after guest flip 4002.
Its archived test save contains a complete 278,528-byte payload
(SHA-256 `21eb0e18…`), accompanied by original `(Auto Save) Gaia`
metadata and the existing app USERDATA. A six-file hash-checked plain
copy into a new external test-only directory succeeded, with every original
and destination SHA matching. No parser, save edit, owner settings access,
or app start was used. The icon is save UI artwork, not a gameplay
screenshot. No stock Continue/Load run has yet validated the copied files
or exact spawn; a later authorized test must use the game's own load menu,
observe an existing AUTOSAVE read and true post-load scene before capture.
This small checkpoint cannot itself turn 1680 registration into rendering.

The original port's `docs/macos-arm64.md` records a successful stock
**Load Game** route into actual combat on its historical M3 Max/MoltenVK
test. It does not specify the selected row, button sequence, or initial
focus for the exact 2c5209 Air host with a seeded Gaia save. No approved
automatic headless menu sequence is known. The independent host supports
a later user-approved visible test window with a temporary external user
root, but this needs explicit activation and a verified labeled Load Game
selection; no change to the user's existing app or save is needed. It is
not authorized or activated here.

The optional reader pins the isolated input file's device/inode, size and
timestamps before guest startup. After ordinary guest reads, it emits one
bounded marker only for complete contiguous coverage of the same existing
278,528-byte file, without logging contents. The exact copied payload
triggered it through the actual ARM64 production file entry; an equal-size
different inode did not. The ARM64 range fixture also rejected gaps, EOF and
overflow. The receipt is only necessary evidence of loading, not proof of
successful decoding or a post-load game scene. A future screenshot needs
the observed stock Load Game route, this receipt, and independent genuine
scene/Metal fit/visual gates. No live SaveData or GPU run was done.

The prepared visible-only validation route uses a distinct window title
**God of War III — Isolated Gaia Test**, a newly copied external user
directory/HOME, and no AudioQueue or physical gamepad enumeration. No
menu selection is automated: focus that window, use the existing arrow keys
and K/Space to select stock **Load Game** and the **(Auto Save) Gaia** entry,
then press F8 once the actual game scene is visible. F8 before the pinned
copied payload is fully read is rejected. After the read, only a newly
rendered frame after a 60-frame delay may enter the exact 16:9-in-4:3
Metal composition and one-file gate. No existing app, personal save,
global display settings or window positions are changed. The new isolated
window is necessarily visible and needs specific permission before launch.
No window/keyboard/game action has been taken in preparing this route.

The isolated Load Game/F8 entry linked and rehashed successfully:
`774f3faefdd984d61a7d2b0903eea4932062e19fcc4b038c1034048ea28d1050`,
external `capture43-gaia-visible-sealed/{capture43,link.json,commands.txt}`.
The launch wrapper requires its explicit visible-test option, 20 GiB
internal headroom and a fresh external user sandbox; it caps the single
process at 240 seconds. This is a link receipt only, not launch or load
evidence.

### Native 21:9 ordering review (no graphics run)

The known 1680×720 packet is VideoOut registration only. Its sealed
renderless host stops inside `register_buffers` before any title draw,
real EOP opcode or VideoOut flip packet. Consequently the 1560 observations
(event 4/index 5, source 1/interrupt 2 and later blank -1/mode 1) are evidence
for 1560 alone, not an admissible surrogate for 1680.

Stock normal callbacks already implement the genuine ordering and must
remain intact if proved for the exact native profile: `finish_event` →
`display.release` → `releaseGuest` → MetalReplay ordered `afterGPU` →
four-byte checked guest backing store + actual graphics event (for source
1), and separately the stock serial VideoOut queue advances status only
after a successful completed scanout. The renderless host deliberately has
none of those callbacks. Adding a success stub, calling the publisher
directly, accepting the bare registration span as a label or
unconditionally overriding the default display width is not justified.

The new ARM64 source-contract test preserved that boundary: 1680×720
single-sample pitch 1792 yields 5,505,024 bytes, while passing that same
pitch into stock two-sample dual-source arithmetic is rejected. Using 1680
as pitch returns 10,321,920 bytes *arithmetically*; it is not an observed
dual-source descriptor, footprint, valid tiled address, or writer lease.
Before normal scene playback, the next bounded witness must independently
capture exact 1680 draw/resolve/depth packets and registry provenance, then
validate the stock release at a genuine completed producer and first real
nonblank output. No callback, default, or gameplay admission changed here.

The authorized one-off bare-process visible Gaia test reached the window and
real VideoOut. Its last retained logs show opening credits and early F8
requests rejected before any full AUTOSAVE read; no PNG. The Air execution
transport disconnected before a terminal receipt was recorded. A later
process check found no matching test process; this does not prove exactly
when or why it exited. The bare host was not exposed to the app-targeted
Mac controls. No global or other-app input was sent.

An independent external macOS app was then staged offline for possible
future exact bundle targeting. The unsigned-wrapper attempt failed strict
verification without valid bundle resources; it was not launched or used
as a workaround. A separate copy was signed with standard local ad-hoc
signing, without entitlement, quarantine, privacy or Gatekeeper changes,
and passed `codesign --verify --strict`. Bundle ID
`org.gow3pc.air.gaia-isolated-test`, signed executable SHA-256
`ee0a65248dad8337b56e169655c933680f43d50f29e8685f408985419679e1a8`.
Original raw `774f3fae…` is unchanged. Signed copy has not been opened;
live app targeting and input permissions still require verification in
a separately approved session. Neither game assets nor save copies
are included in the app wrapper or Git.

### Air 4:3 Gaia signed-window capture

Exact bundle-scoped operation reached stock Load and selected the single
isolated Gaia autosave. The ordinary reader completed 278,528 bytes; a
gameplay view appeared. The original single F8 reached flip 4836 (status
5, no PNG). Exact interior compositing and opaque black bars passed, but
only 35,077 of 589,824 interior pixels had nonzero RGB, below the unchanged
73,728 minimum. The revised isolated path allows one F8 to test at most
eight real rendered samples at least 30 outputs apart, deferring only an
otherwise verified dim frame. Other failures stop; success writes at most
one PNG. The original wall cap still applies. No 21:9 scene was captured.

### Air Gaia timing-only follow-up (no launch)

The first signed test's log was created at roughly 12:57:00 local, Metal
ready was 12:57:20.300, and first PS use was 12:57:42.223. It loaded the
exact Gaia payload and reported the Pos050 341,946,576-byte WAD size
before the first cluster of world shaders (12:59:21.538 onward) and
the genuine in-game F8 refusal at guest flip 4836. The dim-defer variant
was independently sampled with process start 13:07:29.007 and reached
Metal ready 13:09:21.360 (+112.353 s) and the same first PS
13:10:20.669 (+59.309 s from ready). Both runs used fresh isolated
caches, archive/manifest off, original Pair and stock guest assets.
The newer run selected the same read-only autosave and completed 278,528
payload bytes, but only reached host output 3866, still at the Omega
loading view. No Pos050 size witness, F8 or PNG was observed before timeout.
No historical early sampling separates each component of the large
pre-ready gap; no cause is inferred from the AMFI warning or storage alone.

The instrumented runner keeps the same 240-second child cap, independent
asset checks, and exact existing window activation path. It changes no
gameplay or input. It records runner monotonic preflight and wait,
host monotonic-raw main/mount/Screen/ready/window boundaries, and
observer-only first matching stock load, exact checkpoint read, Pos050
size witness and fit-PNG marks. Observer latency is not guest timing;
the WAD size line is not a guarantee of complete I/O, and the fit-PNG
mark never substitutes for manual visual acceptance of a real scene.
Previous preflight already ran offscreen; the same engine only enters
its ordinary AppKit window path after renderer readiness. No separate
hidden game/window handoff or automatic key loop was added.

### Exact 1680 read-only stock packet boundary (offline)

An opt-in compile cohort records only the first actual stock draw,
compute dispatch, or structurally complete EOP 0x47; logs contain typed
register fields and resource-presence bits, not guest addresses or label
values. It does not perform a draw, compute, EOP write or acknowledgement.
The draw/compute/EOP observer consumes a scoped snapshot published only by
successful real VideoOut target registration and verifies the three mapped
pitch-1792 backing spans against a stable runtime generation. It does
not reuse any 1560 packet values or interpret 1680 registration alone as
backing for a real draw. In the existing no-Metal registration host the
target provider deliberately refuses allocation. Thus the new boundary
cannot be reached there, and executing that host would only restate the
known registration evidence. The next genuinely distinct prerequisite is
an independently admitted 1680 stock target provider; until then no
first-packet, release, or scene result is claimed.

### Air verified Gaia 4:3, no-window headless route

The sealed headless v2 host ran one 165.604-second bounded session.
Verified rendered QA views showed Sony credits, title/New Game selected,
then title/Load selected; the three in-engine test pad commands actually
consumed were Circle at output 2081, Down at 2976, and Circle at 3712.
The real guest Load dialog emitted one exact test-owned AUTOSAVE choice
and performed 278,528 bytes of ordinary stock read (checkpoint anchor
3736); Pos050 independently reported 341,946,576 bytes. A later observed
rendered game frame contained Kratos, opponents and terrain, not a menu,
movie, or Omega loader. The isolated capture request then sampled actual
source frame 6486. The real GPU fitted the stock 1280×720 source to
1024×576 inside 1024×768 with two 96-row, opaque-black bars. Exact
interior equality and bar validation passed; 587,613/589,824 content pixels
were nonzero. The saved PNG was manually verified as live Gaia combat
with HUD. Its SHA-256 is
`11a0d8f2ba30669bff0389a2876347d38e91ad39cfe475cbba7c1a8263dee874`.
The other observed frames are private navigation aids, not deliverables.
Only this 4:3 letterbox capture is validated; no native 21:9 scene follows
from it.

The independent stock 1680 allocation fixture did pass in 5.970 s on
Air without boot/input/audio/draw/flip/ACK, admitting three actual native
sRGB targets. The separate headless metadata binary (stock 1680 provider
plus sealed 37 native AOT, width 1680) is linked but has no live PM4,
rendering, or screenshot evidence.

### Native 4:3 Vert+ contract, separate from aspect-fit

The 1024×768 PNG above represents a 16:9 aspect-fit reference, not
completion of native 4:3. The independent native candidate changes the
guest Full/Half render geometry to 1280×960 / 640×480 and changes the
verified original aspect pair from 16/9 to 4/3. Its four checked camera
sites leave the original focal quantity `f` unchanged. The stock
projection path reads `f`, computes `f/aspect`, and consumes their
reciprocals: with an otherwise identical camera, horizontal screen
extent is preserved while vertical frustum tangent extent increases by
4/3. The independent 1680×720 Hor+ profile instead preserves the vertical
extent by scaling focal quantity and aspect together by 1.3125.

Acceptance, still pending: use the same verified Gaia load and comparable
camera pose and scene. Against a real 1280×720 reference, projected world
anchors should retain X for Vert+ and translate Y about 120 pixels; actual
game geometry must fill both newly visible bands, with no fit bars or
stretch. For Hor+, anchors should retain Y and translate X about 200
pixels, and actual objects/terrain must appear in newly visible left and
right bands. Camera/animation discontinuities invalidate the comparison.
Neither assertion is a substitute for observed stock render targets,
ordered PM4, and a real eligible scene.

The native 1280×960 Vert+ CPU observer completed in 1.048 seconds, with
three independent guest slots, observed pitch 1280, and 4,915,200 bytes
of mapped backing per slot; no GPU allocations, draws or flips. Its 37
AOT objects used 32 source-identical sealed prior objects and five
freshly compiled ones. No native 4:3 geometry has yet been rendered.

The 1680×720 first stock PM4 observer completed in 17.416 seconds and
admitted the three real Metal targets before the genuine non-indexed
primitive 17 rectangle, three vertices, one instance, exact
VS 2bde139b2d7fe5be and PS 2bde139bde4ef56e, generation 18. This
observed 1792 pitch, tile count 1376256, format 0x28828 and attributes
0x1ca, with no second color/depth attachment. There was no GPU draw,
flip, EOP ACK or PNG. Actual worker stop reported the exact no-dispatch
terminal; the original outer test receipt had an empty terminal, and
offline replay recognizes the worker line only if it is unambiguous.

The 1680 one-rectangle GPU witness then completed in 7.200 seconds:
stock slot zero, exact 16-byte live fragment constant, generation 18,
original shaders, Load/Store, submitted/drained, and 1,209,600/1,209,600
nonzero sentinel pixels replaced by shader zeros. No flip or EOP was
allowed. Its separately authorized post-rect observer took 6.672 seconds
and saw real EOP 0x47 (length 6, event 4/index 5, source 1/IRQ 2) and a
concurrent slot −1/mode 1 request, with no ACK. The actual EOP four-byte
destination had one direct mapped owner and writable protections
(0x33), physically separate from all three video slots. The next
4:3 observer took 3.034 seconds and confirmed three actual stock Metal
targets plus a real full-frame 1280×960 first rectangle (pitch 1280,
tiles 1228800, independently matching shader IDs from the 1680 probe).
It never dispatched, and no native gameplay frame of either ratio exists.

The regular Play EOP compiler/renderer does not recognize a special
label-allocation type. It binds stock `finish_event -> releaseGuest ->
finishGeometry -> afterGPU -> publish`, validates actual writable backing
at publication, and raises graphics event 0x40 only after a successful
write. The independent 1680 signal candidate adds the observed shape,
unique non-overlapping direct owner, live graphics subscription, and
a same-generation restriction, without imposing an invented allocator
type. The real stock publish remains ordered behind GPU completion.
Read-only successor WAIT and actual blocked graphics waiter census are
distinguished from eventual kernel event return. The observed type 3 is
just an allocation type, and a waiter count is not consumption. Flip
remains forbidden in this candidate; any future return to ordinary Play
must keep genuine `submit_flip -> scanout_frame -> present completion ->
guest flip event` intact, never inject success or fake labels.

### Native stock handoff and the through-LOAD route

The first registered 1680×720 handoff completed in 11.819 s (host
`7cbb9a9a4ef921feb4d4d67be3712fa4004619315c816cc9f28ea485363975a6`):
generation 18 real rect, full sentinel replacement, 4-byte genuine EOP,
actual graphics 0x40 return, and one real stock complete slot 0 flip.
The ordinary VideoOut pending/count/arg/event path ran only after the real
Metal callback succeeded; the second request was refused. Observer final
counters were one draw, one flip, three registered slots. This qualifies
the handoff, not gameplay. The prior signal-only run that timed out stays
censored even though a genuine write and CPU return were individually logged.

Do not add another per-packet progression gate after this handoff. For a
native Gaia diagnostic use the already demonstrated isolated ordinary
Load Game path, replacing the fit-mode host with a separate full stock
`Screen.display` provider sized from the exact boot/patch/AOT profile.
Use the normal registered flip, release, render, flush, query and DMA
callbacks and preserve production failure propagation. Keep only the
native VideoOut's initial actual descriptor/range checks (1680x720,
1792, 5505024 bytes; 1280x960, 1280, 4915200 bytes), not the metadata
adapter which stops the first packet. Do not use the 16:9 Pair proof to
override the native guest; keep the real graphics Pair as the graphics
binding and independently seal the 37 native CPU AOT objects. No window.
The headless navigation currently hard-rejects images other than 1280x720;
parameterize by sealed native profile, use aligned Metal readback row for
1680 and copy only active pixels. Keep visual preview IDs tied to stock
LOAD menu actions and require the genuine existing read-only Gaia payload
read before recording any game still. Native captures copy the stock
completed scanout directly; do not use the aspect-fit compose path.

Preserve normal positive/negative render checks as authored (not guessed
from VideoOut). The first dual-color branch in Submit.c obtains width,
height, pitch, and encoding from the actual SRD. DualColorLayout.h rejects
a non-matching pitch except the previously verified 540p case; Screen.m
accepts actual live resolved/readable Metal source or its existing checked
uniform backing only. A failure should record the actual first dimensions,
stride, format, descriptor, role and producer generations, and only then
justify a layout change; 1792 display pitch does not establish native dual
or depth pitch. Thus the stock through-LOAD pilot can progress in one
bounded attempt or produce the real earliest rejection without relaxing
render, interop, or GPU event semantics.

The separately linked 4:3 genuine EOP candidate
`fdf07702757a41c07eaa399082a10e1c2d57ea803186f4166d7ac773ae49e024`
was not entered in this turn. Its strict codesign process was still in
uninterruptible wait after 5:03; the launch shell was withdrawn and the
verification process orphaned without force-killing it. No GPU process or
run directory existed. This does not qualify genuine 4:3 EOP delivery.

The ARM64 CPU test `air_native_world_profile.c` independently validates
6912/5120-byte aligned Metal readback rows for the two actual active extents,
and rejects absent, incorrect and cross-profile size/pitch contracts.
These rows differ from guest tiling and are not screenshot evidence.

### Full stock native Gaia offline link

The Mac-only `G3_AIR_NATIVE_STOCK_FLOW` keeps the known matching native
registration checked at first VideoOut publication; thereafter the host
uses the entire normal stock display provider, not the one-packet
diagnostic adapter. The original Gaia stock menu and read-only SaveData
handler are shared. Final output reads only the true active dimensions
with a Metal aligned row, no fit shader or resize. It requires a fresh
rendered frame after the exact read and externally reviewed stock scene
preview; a full-edge predicate rejects black-edged material before
writing one final file. The PNG is still only a candidate for manual
geometry comparison to the reference before delivery.

Both full providers have been linked offline as ARM64 with 37 per-profile
native AOT members and the previously successful headless Gaia donor:
Hor+ `63336d42b84d75b4609f0ed2dfd4edd9802471cbbb9980a8585e2a367ede6cf9`,
Vert+ `fe6ac53f489f7d392162f45e49e47c9a06c5cf1ab7d9f38db2adf80ea246dc5b`.
Static symbol inspection finds no AudioQueue/AudioDevice/AudioUnit output
hooks; inherited decoder-only AudioConverter remains as on the donor.
No live run and neither candidate qualifies a screenshot. The separate
launcher's host pins are deliberately closed until approved normal strict
verification; do not bypass that gate. Sealed prior captures, assets,
checkpoints and executables are unchanged.

For acceptance, pin the existing letterboxed Gaia reference by its exact
SHA and compare only its active 1024x576 rectangle (y=96..671). The
read-only `air_native_gaia_geometry.py` looks for near-exact central
geometry across all four quadrants after accounting for the known 0.8
reference capture scale. Inspect at least six static world landmarks and
request genuinely new world details on both widened edges (or both
vertically extended edges). Exclude moving actors, HUD and subtitles
from landmark review. Crop/stretch, same-size but misframed shots and
only one visibly new edge do not pass. The helper quantifies the supplied
landmarks; human review still confirms matched world details, clear
same-scene camera, and no bars. It never emits edited images.

The earlier verifier exited while unattended; no outcome was recovered.
The independent Hor+ strict verifier opened the same 43,796,760-byte
regular external Mach-O on two read-only descriptors (inode 1967529,
85,544 allocated 512-byte blocks). A one-second sample while the process
was uninterruptibly waiting attributed 795/795 samples to
`SecStaticCodeCheckValidityWithErrors → multipleHashFileData →
scanFileData → FileDesc::read → read`. This is evidence for target-file
read blocking during normal verification, not evidence of a signing
service RPC or a diagnosed disk fault. No competing verifier was started.
The optional launcher input supports a private internal executable-only
copy if later needed; both SHA pins and normal strict verification remain
mandatory. Original external executable, assets and save path remain pinned.

### First full native Hor+ runtime, not just first packet

The external exact original 63336d42… passed normal macOS strict
verification (exit zero, valid on disk and designated requirement
satisfied, 07:07:45 UTC). Its first 240-second run ended before main:
zero-byte log, a 797-sample snapshot entirely at `_dyld_start+0`, no
window and no image. A separate authorized test of one identical
43,796,760-byte executable in a private internal temporary directory
used normal strict verification under the same SHA, with all assets,
checkpoint and writable scratch still external. Original and staged
SHA (including signature bytes) remained exact after exit.

The split-budget original game reached Metal in 2.848 seconds, truly
registered 1680x720, pitch 1792, native extent 5,505,024 bytes and
generation 18, performed 1,227 ordinary guest flips with no fabricated
signal, and exited in 37.304 seconds on `GNM dual color descriptors`.
The stock USERDATA title stage completed first; this is not Gaia
AUTOSAVE actually loaded. One preview showed a studio logo only; no
controller action was taken and there was no final PNG. Stock production
format/pitch validation was unchanged. The new opt-in diagnostic
separately classifies the real dual SRD/attachment failure bits and
coherently snapshots all three backing ranges without accessing or
writing their pixel/guest data. A 4:3 footprint of 9,830,400 B is valid
under the existing stock contract only if its real 2x SRD independently
reports the corresponding dimensions/format and pitch 1280.

### Actual 1680 dual layout refusal and narrow independent repair

The live diagnostic b9919695… completed normal strict validation through
the identical internal executable-only staging. At 1,113 flips it took
the normal first dual-color guard and rejected **only bit 8**. Actual
source 1680x720, SRD pitch 1792, format 0x24a, mode/sample flags
0xe4e10f2e are stock; CB0/1 format 0x28e28, pitch word 0xdf000df,
slice 0x53ff and attrib 0x1ca/0x1ce. The three bases at VM generation 18
had direct write/read backing, one owner of type 3 each and sufficient
VM and owner bytes from the bases. No partial guest access or operation
was used to infer the result. There was no valid gameplay PNG.

The vendor tile14 BGRA32 two-sample calculation gives exactly
1792x768, 11,010,048 bytes for the SRD, independently of VideoOut
dimensions; each actual CB register footprint gives 5,505,024 bytes.
Default stock acceptance of 1280 and all other modes stays unchanged.
The independent padded proof only permits the live matched Hor+ dual
shape and holds the VM read lock while checking real allocations,
permissions and each padded physical range, rejecting aliases or missing
owner coverage. The initial fallback actually reads all 11,010,048 bytes
under the same lock and retains the stock uniform-data check. If an
actual live source exists, normal stock resolve and normal writes are
used. This is a candidate until the real stock session passes its old
boundary. The 4:3 live descriptor has not been captured; no 4:3
render-path change is inferred from these results.

### Fixed boundary; newly observed title composition

The repaired d6487b7d… guest passed actual padded-source admission and
stock geometry submission. It then presented at least 13,440 logical
stock flips and reached the real animated title after an observed
credit-scene action. Presenting logo, left rain and right character,
and showing the Circle icon is not evidence of selectable text or
gameplay. Three genuine title previews do not show New Game / Load /
Options / Treasures or the Select label, while the existing actual
16:9 title sandbox image shows them. Two recurring luma discontinuities
are exactly at columns 198 and 1482 in those 1680-wide frames
(median across rows: 14 and 11–12 luma units; neighboring columns
mostly 0–1), consistent with a centered nominal 1280-wide layer
boundary, not proof of whether a glyph draw was skipped or its
composition clipped/filtered. We did not send Down, confirm, or any
blind LOAD input. The standard 240-second post-ready bound expired
(243.939 seconds including measured readiness and cleanup); no Gaia
AUTOSAVE read, no gameplay candidate. Sole GPU lane released.

The opt-in UI trace arms only when a dedicated headless request marker
is consumed on a rendered frame. It logs limited stock renderer draw
requests and actual encoded geometry/fullscreen operations for the next
two frame intervals, source/declared and destination dimensions,
viewport/clipping data, program IDs and renderer role flags. It logs no
guest pointers or pixels. Compare same-stage stock 16:9 and native
using the proof before changing a crop/viewport: neither the misplaced
rectangle nor the exact point where font first vanishes is asserted
from the screenshot alone.

Both trace hosts have now linked offline: Hor+ with the proven dual
pitch repair `c85dca8547b3cdbcbcd0a98f1c3c66277f3b470b5a8984bd05d0831204a2c675`;
the exact stock 16:9 Gaia control with only the two trace-bearing
objects rebuilt (37 original AOT members unchanged)
`b3012168523bafaf60e2a0417c910db40d2d4398f240dc200dca7ddab79eb53c`.
Neither trace was run or strictly verified in this offline batch.

### Matched native vs stock menu disposition

On Air, the 16:9 menu witness completed in 69.117 s (ready 1.148 s);
the Hor+ witness completed in 95.472 s (ready 1.152 s). Each has 768
bounded records and was intentionally stopped once trace ended. The
visually verified original title lists full LOAD/NEW GAME/etc. on 16:9,
but the Hor+ title remains without all labels. Neither attempted LOAD.
Both strict same-byte stages are genuine and no Game still was emitted.

The 6-element geometry groups eb509171…/…48e7d775 (81 draws),
b82b5d27…/…788ca516 (30), and 37a92f12…/…625e805d (21) were
actually encoded in both and not skipped. Their visible-width
scissor and viewport were 1280/640 versus 1680/840 as expected.
The final sampled fullscreen Metal stage reads an equal-sized native
source and destination on both, so neither the final macOS copy nor
PNG export performs 16:9 stretching. Do not infer font identity from
these counts or treat the central seam as proof of a particular shader.

Two tighter diagnostic hosts additionally report the actual bound
sampler, normalized descriptor fields, realized Metal image extent,
alpha state/program variant and host-supplied logical/physical
auxiliary dimensions for three draws from each candidate 2D group.
No guest addresses/raw buffers are logged. The static Air rebuilt
vertex sources for corresponding program IDs use bound transforms,
not a demonstrated baked 1280 vertex constant. They don't establish
the exact fragment program behavior of sealed 2c5209. Both bindings
hosts linked offline only; stock SHA a9a4b5ec06236832068e30a0b6dbef377cc3cdc81ea2760dd284307c8ff86b60;
Hor+ SHA 8cc18d33a0c23dc1b75e23a8843a86dd129e1ab6d102214aa4b82fe70eb21b41.

The separate 1280×960 full stock host fe6ac53f… is now configured in
the isolated runner. It does not enable the Hor+ dual-padding variant.
Its own ordinary strict verification and opt-in actual world run are
still required; neither 16:9 nor Hor+ menu behavior is assigned to it.

### Native-sized 4:3 actually loads Gaia, but guest scene still letterboxes

The independent Vert+ 1280x960 host fe6ac53f… completed normal strict
verification of its byte-identical private staged executable. Real Metal
ready at 1.452 seconds; live VideoOut registered 1280x960/1280,
4,915,200 bytes per slot at generation 18. Visual original menus were
readable unlike Hor+; we confirmed the actual LOAD highlight, stock
SaveData selection and the exact read-only Gaia 278,528-byte AUTOSAVE.
Real Gaia battle and HUD/tutorial frames were observed. A pixel-row
census of the menu and two distinct world previews shows RGB nonzero
only on rows 120–839, with exactly 120 completely black rows top and
bottom. No native world image was accepted or uploaded. After 8,965
stock flips the formal edge guard independently refused capture; the
runner reached the planned game terminal at 182.319 s.

In the successful stock scanout, source and destination are matched
active extents and the host applies the full-texture copy/optional gamma
without a fit compositor. Direct image readback is also uncropped.
Thus the 720-line active content originates before that host output
step. The candidate boot's camera intent/projection literals do not
prove per-world-pass viewport and composition changed. No renderer
change is made without that evidence. The fresh trace gate requires
the exact read and visual battle preview, then records actual indexed
viewport/scissor, sampled source sizes, real fullscreen XYZ/UV inputs
and ordered scanout sizes for two frames. It does not claim that a
measured crop always implies a wrong viewport rather than a late pass.

### Proven final Vert+ rectangle and first full-height real Gaia image

The role-bounded world trace 1bdcd5a0… on Air saw 256 real color
draws, 48 fullscreen operations and three contiguous completed stock
scanouts, after the precise isolated Gaia AUTOSAVE read. The 960-line
registered color and 480-line half color targets are native. For every
VideoOut slot, the final scene strip 6d2dc8a4d84593a1 /
6d2dc8a47f6d9c23 follows the clear, with same-sized 1280x960 source
and target, actual viewport 1280x960, and UV (0,0) to (1280,960).
Only the four clip-space destination Y coordinates are ±0.75. The
native frame is squeezed into the middle 720 rows before host scanout.

The separately gated 1ea90fe6… host only changes those exact destination
coordinates to ±1 once the ordinary stock Gaia checkpoint read and
visually observed world allow it. All shader code, source UV, camera and
other draws are unchanged. Positive and negative ARM64 C fixtures
cover exact shape, wrong shader, wrong source height, slot, auth,
UV alteration and already-expanded shape. In the actual normal
Gaia run it queued the matched stock draw, presented through frame
10702, and read back one full 1280x960 stock frame. Candidate SHA
e3169b0597669f7be3f4356562e41ffca4a2791d403898564a75ff90bb41eace.
It is a raw live Gaia battle view with genuine continuous geometry to
both outer edges; no black bars, post-crop or artificial fill.
No normal or 21:9 renderer behavior was changed.

Different combat frames move the stock camera. Existing 16:9 records
have not matched the same camera pose in all quadrants. The closest
available at this checkpoint has four centered patch matches all in
one quadrant; do not claim exact 16:9-vs-4:3 camera comparison yet.
For a paired rerun collect a small early burst at equal numbered
rendered outputs after the proven original Gaia read and initial
world-active marker, no gameplay input; then choose a pair only when
several actual static features identify a common camera. Never use a
crop of the native still as independent 16:9 evidence.
