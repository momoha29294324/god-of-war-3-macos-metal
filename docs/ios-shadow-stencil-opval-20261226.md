# Gaia first-battle shadows on Metal 4

The iPhone test of `68bb087` still lacked shadows. Disassembly of the locally
signed IPA confirmed that its front/back OPVAL selection was present. The
[earlier mask experiment](https://github.com/devinhurry/gow3-macos-arm64/blob/d7d5c4ee/docs/ios-shadow-stencil-opval-20261226.md)
observed 38,999 dark pixels when changing the producer reference. It sampled
one receiver during loading. Its preview still showed the loading emblem.
That count could not establish what reached the ground in battle.

The new experiment is on `exp/shadow-stencil-opval` at `6b61574`. Mac
gameplay and a controlled comparison of final output are recorded below.
iPhone visual acceptance is pending.

## What the material shaders read

For a converted fragment that uses screen coordinates the scale on each
axis is `logical / (physical == 0 ? logical : physical)`. When both values
are zero this is 0/0. See the [FragCoord emitter](../gpu/shadps4/shader_recompiler/backend/spirv/emit_spirv_context_get_set.cpp)
and [DefinePushDataBlock](../gpu/shadps4/shader_recompiler/backend/spirv/spirv_emit_context.cpp).

| Guest buffer 0 | Byte offset | 32-bit word |
|---|---:|---:|
| Last packed buffer offset | 116 | 29 |
| Motion parameter | 120 | 30 |
| Physical scene extent | 124 | 31 |
| Logical scene extent | 128 | 32 |
| First logical image extent | 132 | 33 |

The old indexed path wrote the two extents to 29 and 30. Its image slot
formula could then overwrite 32. Post draws also wrote the wrong fields
and sometimes mixed in the input extent. The original experiment checked
the atlas extent at 36, which is a separate field.

Disassembly of the `21c732` guest library found 353 fragment entries reading
both scene fields. They include `3ea8243dc299f63d` variants 1 and 2 and
`afcf54ae8793e4b3` variants 0 and 1. Of 1,363 exported entries, 1,249
declare the same three offsets (124, 128, 132) and 114 have no AuxData.
This scan found no scene fields at words 29/30 in that library. The
`2c5209` Mac test image has the
same guest library, JSON and all six recipes for the D2 material and the
`3af97853811d0c07` receiver. The final tests also mounted the actual
`21c732` image with the IPA's pair and seed.

[GuestAux.h](../packaging/ios/GuestAux.h) fixes the layout for indexed and
post draws. The 540p and 720p AOT profiles each use a 1:1 scale. Zero image
overrides ask the shader for the actual view dimensions, including the
2048² depth atlas. The unified descriptor index can include buffer aliases
and cannot be inferred from the Metal texture slot alone. The separate
native shader size table is unchanged.

The earlier Mac patch (`6eca0b1`) and iOS Build 29 test (`0f0ca0b`,
`5261a7f`) populated empty words 31/32 only for the original D2 `_2`
entry with matching reflection. The Build 28 stencil experiment
(`68bb087`) branched from `a987175` without that patch.
[Issue #1](https://github.com/devinhurry/gow3-macos-arm64/issues/1) tracks
the remaining [field layout validation](../packaging/ios/SHADER_COVERAGE.md#guest-buffer-0-field-layout)
across shader builds and resolved variants.

## Stencil and caster bias

The [GCN opcode definitions](../gpu/shadps4/video_core/amdgpu/regs_depth.h)
distinguish Ones (2), ReplaceTest (3) and ReplaceOp (4). These write 255,
the low byte and the high byte respectively. The prepass uses 3. The old
experiment collapsed different classes into 1. At both gameplay probes
(60 and 119) each resolution showed three Equal/ref 0 and three Greater/ref
95 receiver draws with mask 95. Changing every class affected their
coverage. The new reference follows the front descriptor on both faces
when backface control is disabled, consistent with the
[upstream register translation](https://github.com/shadps4-emu/shadPS4/blob/main/src/video_core/renderer_vulkan/vk_rasterizer.cpp).
Disjoint read and write bits can share one reference. Incompatible
reachable requirements stop the draw with `gnm-unsupported-stencil-reference`.

The shadow casters also requested polygon offset (`0x1a42`, slope 256,
units 20000 or 30000). The adapter now sends the guest units, slope / 16
and clamp through [Metal 4 setDepthBias](https://developer.apple.com/documentation/metal/mtl4rendercommandencoder/setdepthbias%28_%3Aslopescale%3Aclamp%3A%29?language=objc)
and resets them on the next unbiased draw. This follows the repository's
register translation. The comparison below holds stencil and bias fixed,
so it only isolates the effect of the scene fields. No blend mask, shader,
attachment store action or sample count was overridden in the candidate.

## Controlled 540p comparison

The private Mac test `allmask540` used the same game and `21c732` inputs as
`active540`. It followed the receiver's color address through the existing
MSAA resolve and matched the actual texture or its parent at fragment bind.
Group 217 recorded 140 such binds from 19 different fragment program IDs
at slots 1–4. All exposed blue as red. D2 accounted for 80 binds. A separate
D2-only toggle on `2c5209` did not reproduce the broad ground change.

During two short intervals only the converted consumers of this resolved
texture alternated the two scene fields between zero and `0x021c03c0`.
These are adjacent outputs from a running game. The zero condition isolates
the old missing fields, with the rest of the candidate kept intact.
The comparison uses the original output PNGs and 45 rows of the resolved
mask (y = 6 + 12i, i = 0…44). The sparse copy used the existing command
buffer and was read after normal completion. No extra render pass, Store,
GPU wait, replacement shader or full intermediate readback was needed.

| Output frames | Mask groups | Points | Zero | Correct | Zero | Correct |
|---|---|---:|---:|---:|---:|---:|
| 3436–3439 | 158–161 shadow | 1,662 | 102.65 | 84.88 | 103.37 | 85.76 |
| 3436–3439 | 158–161 lit | 3,951 | 101.44 | 99.21 | 99.30 | 97.21 |
| 3496–3499 | 218–221 shadow | 2,399 | 105.72 | 85.14 | 100.05 | 83.43 |
| 3496–3499 | 218–221 lit | 1,678 | 104.84 | 105.58 | 105.92 | 104.37 |

Each cell is the mean of floor((R + 2G + B) / 4) on an 8-bit scale.
Use the ground on either side of the actors, x in [0,285) or [745,910)
and 300 ≤ y ≤ 458. Keep the same positions across each four-frame window,
with mask B below 32 throughout for shadow or at least 224 throughout for
lit. The large drop follows the mask while lit ground remains close to its
previous brightness. In the second window the shadow reaches both sides of
the group. The comparison measures the material response. Exact shadow
length and placement still need a device check against the game in motion.

See the [handoff](ios-shadow-handoff-20261226.md) for private run locations,
inputs and device checks. The control switches and probes stay outside the IPA.
