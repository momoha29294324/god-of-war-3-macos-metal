# SPDX-License-Identifier: GPL-2.0-or-later
"""Capture-free GCN fragment translation and guarded offline candidates.

The legacy translator handles a provable depth-only subset.  Offline GCN
candidates include draw-dependent state and must be matched at runtime.
"""
from pathlib import Path
from typing import NamedTuple, Optional
import hashlib
import re
import shutil
import struct
import subprocess


class Unsupported(ValueError):
    """The original records do not prove the inputs needed for translation."""


def build(ps4_root: Path, gcn_build: Path, out: Path) -> Path:
    """Build the small host adapter against an existing PS4 Native GCN archive."""
    ps4_root, gcn_build, out = map(Path, (ps4_root, gcn_build, out))
    include = ps4_root / '3rdparty/gcn-recompiler/include'
    library = gcn_build / 'libgcn_recompiler.a'
    source = Path(__file__).with_name('gcn_static_fragment.cpp')
    compiler = shutil.which('clang++')
    if not compiler or not (include / 'gcn_recompiler.h').is_file() or not library.is_file():
        raise ValueError('Missing clang++, GCN headers, or the existing GCN archive')
    out.mkdir(parents=True, exist_ok=True)
    executable = out / 'g3-static-fragment'
    subprocess.run([compiler, '-std=c++20', '-O2', '-I' + str(include), str(source),
                    str(library), '-o', str(executable)], check=True)
    return executable


def _header(data, stage):
    if not isinstance(data, bytes):
        raise Unsupported('stage header must be bytes')
    fixed = 60 if stage == 'fragment' else 40
    if len(data) < fixed or len(data) > 4096:
        raise Unsupported('invalid linked stage header')
    code_offset, marker = struct.unpack_from('<II', data, 8)
    count = data[3]
    length = fixed + count * 4
    length += data[56] * 2 if stage == 'fragment' else data[36] * 4 + data[37] * 2
    if code_offset != len(data) or marker != 0xffffffff or (length + 3) & ~3 != len(data):
        raise Unsupported('invalid linked stage header bounds')
    return count


def _depth_only_spirv(data):
    """Require exactly one depth output and no inputs or external resources."""
    if len(data) < 20 or len(data) % 4:
        raise Unsupported('invalid SPIR-V length')
    words = struct.unpack('<' + 'I' * (len(data) // 4), data)
    if words[0] != 0x07230203:
        raise Unsupported('invalid SPIR-V magic')
    decorations, variables, function_operands = {}, [], []
    fragment = False
    in_function = False
    at = 5
    while at < len(words):
        opword = words[at]
        count, opcode = opword >> 16, opword & 0xffff
        if not count or at + count > len(words):
            raise Unsupported('invalid SPIR-V instruction')
        operands = words[at + 1:at + count]
        if opcode == 1:  # OpUndef; unresolved values cannot be specialized safely.
            raise Unsupported('SPIR-V contains an undefined value')
        if opcode == 54:  # OpFunction
            in_function = True
        if in_function:
            function_operands.extend(operands)
        if opcode == 56:  # OpFunctionEnd
            in_function = False
        if opcode == 15 and len(operands) >= 2 and operands[0] == 4:
            fragment = True
        elif opcode == 71 and len(operands) >= 3:
            decorations.setdefault(operands[0], []).append((operands[1], operands[2]))
        elif opcode == 59 and len(operands) >= 3:
            variables.append((operands[1], operands[2]))
        at += count
    # The upstream compiler emits a universal push-constant block even when
    # unused. Permit it only if its variable ID never occurs in any function.
    if (not fragment or
            any(storage in (0, 1, 2, 4, 12, 5349) for _, storage in variables) or
            any(storage == 9 and ident in function_operands for ident, storage in variables)):
        raise Unsupported('SPIR-V uses dynamic inputs or resources')
    outputs = [ident for ident, storage in variables if storage == 3]
    if len(outputs) != 1 or (11, 22) not in decorations.get(outputs[0], []):
        raise Unsupported('SPIR-V is not a single depth output')


def translate(compiler: Path, job: dict, destination: Path) -> tuple[bytes, bytes]:
    """Translate a validated linked record; return SPIR-V and its G3P2 layout.

    The caller must supply the VS and PS headers, code and technique from the
    same verified WAD record. A code-less footer is deliberately not inferred.
    """
    ident = job.get('id')
    technique = job.get('technique')
    if (job.get('stage') != 'fragment' or not isinstance(ident, str) or
            not re.fullmatch('[0-9a-f]{16}', ident) or int(ident, 16) == 0 or
            not isinstance(technique, dict) or technique.get('fragment') != ident or
            not isinstance(technique.get('vertex'), str) or
            not re.fullmatch('[0-9a-f]{16}', technique['vertex'])):
        raise Unsupported('missing or inconsistent linked technique')
    if not isinstance(job.get('semantics'), dict):
        raise Unsupported('missing verified texture semantics')
    _header(job.get('vs_header'), 'vertex')
    ps = job.get('ps_header')
    if _header(ps, 'fragment') or ps[56]:
        raise Unsupported('resource or interpolant metadata requires draw state')
    code = job.get('code')
    if not isinstance(code, bytes) or len(code) < 12 or len(code) > 65536 or len(code) % 4:
        raise Unsupported('invalid GCN code')
    token, distance = struct.unpack_from('<II', code)
    if (token != 0xbeeb03ff or struct.unpack_from('<I', code, len(code)-4)[0] != 0xbf810000 or
            not len(code) <= (distance+1)*8 <= 65536):
        raise Unsupported('invalid GCN code bounds')
    # A non-barycentric Metal profile does not materialize barycentric VGPRs.
    # Merely observing no SPIR-V input therefore cannot prove they were unused:
    # upstream optimization can discard undefined values. Until the upstream
    # decoder exposes def-use information, accept only the independently
    # checkable no-input form: one inline-constant move to v0, depth export of
    # v0, and end. The GCN compiler still translates the original instructions.
    if len(code) != 24:
        raise Unsupported('GCN register inputs cannot be proved independent')
    _, _, move, export, sources, end = struct.unpack('<6I', code)
    if (move & ~0x1ff != 0x7e000200 or
            (move & 0x1ff) not in (128, 240, 241, 242, 243, 244, 245, 246, 247) or
            export != 0xf8001881 or sources != 0 or end != 0xbf810000):
        raise Unsupported('GCN register inputs cannot be proved independent')
    regs = struct.unpack_from('<10I', ps, 16)
    ena, addr, depth = regs[4], regs[5], regs[8]
    if (regs[2] != 1 or regs[3] != 0 or regs[6] & 63 or not depth & 1 or
            depth & ((1 << 1) | (1 << 2) | (1 << 7) | (1 << 8)) or
            ena & addr & (1 << 14)):
        raise Unsupported('unproved color, depth, interpolant, or sample state')
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError('translation destination must be empty')
    ps_path, code_path, output = (destination / name for name in ('ps.header', 'code.bin', 'out.spv'))
    ps_path.write_bytes(ps)
    code_path.write_bytes(code)
    try:
        result = subprocess.run([str(compiler), str(ps_path), str(code_path), ident, str(output)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unsupported('GCN translation could not complete') from error
    if result.returncode:
        raise Unsupported(result.stderr.decode('utf-8', 'replace').strip() or 'GCN translation failed')
    spirv = output.read_bytes()
    _depth_only_spirv(spirv)
    return spirv, struct.pack('<4sQBBBB', b'G3P2', int(ident, 16), 16, 0, 0, 0)


# Virtual addresses used only while compiling a candidate.  The resulting GCN
# object stores the SRT program, not these pointers or descriptor contents.
_EUD = 0x100000
_IMAGES = 0x200000
_SAMPLERS = 0x300000
_TABLE_WORDS = 1024

# One linked hero material samples a multisample surface through a 2D
# semantic. This is a separate candidate, never a change to the WAD's
# declarations. LiveShader still checks every specialization before use.
HERO_MSAA = 'srgb-hero-msaa'
_HERO_DEGAMMA = {2, 5, 6, 9}


class CombatMaterial(NamedTuple):
    degamma: tuple
    multisample: Optional[int] = None


# The two stages of a linked pair share a technique prefix. Either member
# of a group can own the compiled object after deduplication. Only the
# additional candidate gets these sampler and WhiteBuffer bindings.
COMBAT_SRGB = 'srgb-combat-samplers'
_COMBAT_MATERIALS = {
    (prefix + ps, prefix + vs): material
    for prefixes, ps, vs, material in (
        (('7ad66156', 'ef55224a'), '444ed1ca', '8634f5c0', CombatMaterial((2, 5))),
        (('b03a4e72', '1761ffe4'), '7e41777b', '8634f5c0', CombatMaterial((2, 5, 6))),
        (('15734c2a', 'c62487b0'), '1f9c9782', '8634f5c0', CombatMaterial((2, 5))),
        (('0674f5cf', '306d86e8'), '0c68fe72', '46a92be8', CombatMaterial((3, 4), 5)),
        (('6587a853',), '353072d6', '46a92be8', CombatMaterial((2, 5, 6, 7, 8), 9)),
        (('5174400a', '9da2a5c7'), 'c2f4dc38', 'e8b022b9', CombatMaterial((4, 5, 6), 7)),
        (('ae6d8bae',), '7553883f', '8634f5c0', CombatMaterial((2, 5, 6), 7)),
        (('626c063a', 'a43ce430'), '5d4f73fb', '8634f5c0', CombatMaterial((2, 6, 7), 8)),
    ) for prefix in prefixes
}


def combat_material(job):
    return _COMBAT_MATERIALS.get((job.get('id'), job['technique'].get('vertex')))


def hero_msaa_pair(job):
    return (job.get('id') == '3e8ae3f5f3186ce0' and
            job['technique'].get('vertex') == '3e8ae3f5a3a4414c')


def _pixel_inputs(vertex, pixel):
    """Derive SPI_PS_INPUT_CNTL from the linked GNM semantic declarations.

    This is the PixelInputs mapping in OlympusPort's contrato.cpp.  A missing
    vertex export is a default input; packed semantics have a different ABI.
    The GCN compatibility test still checks the draw's actual input controls.
    """
    _header(vertex, 'vertex')
    _header(pixel, 'fragment')
    vs_at = 40 + vertex[3] * 4 + vertex[36] * 4
    exports = {}
    for i in range(vertex[37]):
        semantic, output = vertex[vs_at + 2*i:vs_at + 2*i + 2]
        if semantic in exports and exports[semantic] != output:
            raise Unsupported('ambiguous vertex output semantic')
        exports[semantic] = output
    ps_at = 60 + pixel[3] * 4
    count = struct.unpack_from('<I', pixel, 40)[0] & 63
    if count > 32 or count != pixel[56]:
        raise Unsupported('pixel interpolant count disagrees with linked semantics')
    inputs = []
    for i in range(count):
        semantic, = struct.unpack_from('<H', pixel, ps_at + i*2)
        if semantic & 0xe000:
            raise Unsupported('packed pixel semantics')
        output = exports.get(semantic & 255)
        if output is not None and output & 0xc0:
            raise Unsupported('packed vertex outputs')
        control = (output & 31) if output is not None else 32
        if semantic & 0x1000:
            control |= 32
        inputs.append(control | (semantic & 0x700))
    return inputs


def _texture_words(shape):
    # A candidate, not a claim about the live texture: unorm, RGBA8,
    # identity channels, dimensions selected from the WAD/eboot semantic.
    # Actual view, number conversion, sampler and other specialization fields
    # must match gcn_shader_is_compatible before this variant can be used.
    image_type = {'texture2d': 9, 'texture3d': 10, 'texturecube': 11,
                  'texture2darray': 13}.get(shape)
    if image_type is None:
        raise Unsupported('unknown texture semantic shape')
    return [0x4000, 10 << 20, 0, (image_type << 28) | 0xfac, 0, 0, 0, 0]


def _candidate_memory(pixel, technique, semantics, sampler='normal', candidate_shapes=None, *,
                      hero_msaa=False, combat=None):
    """Lay out the declared GNM usage into synthetic user-data tables."""
    if not isinstance(sampler, str):
        raise Unsupported('unknown sampler candidate')
    sampler_bits = {'normal': 0, 'degamma': 1 << 20,
                    'degamma-unnorm': (1 << 20) | (1 << 15)}.get(sampler)
    if sampler_bits is None:
        raise Unsupported('unknown sampler candidate')
    textures = {}
    declarations = technique.get('textures')
    if not isinstance(declarations, list):
        raise Unsupported('missing texture declarations')
    for row in declarations:
        if (not isinstance(row, (tuple, list)) or len(row) != 2 or
                any(not isinstance(x, int) or isinstance(x, bool) for x in row)):
            raise Unsupported('invalid texture declaration')
        slot, semantic = row
        if not 0 <= slot < 64 or semantic < 0:
            raise Unsupported('texture declaration outside candidate table')
        value = semantics.get(str(semantic))
        if not isinstance(value, dict) or value.get('shape') not in (
                'texture2d', 'texture3d', 'texturecube'):
            raise Unsupported('texture semantic is unavailable')
        shape = value['shape']
        if slot in textures and textures[slot] != shape:
            raise Unsupported('conflicting texture semantics')
        textures[slot] = shape

    usage = [tuple(pixel[60+i*4:64+i*4]) for i in range(pixel[3])]
    degamma_slots, msaa_slot = (), None
    if hero_msaa:
        if (textures.get(11) != 'texture2d' or candidate_shapes is not None or
                [slot for kind, slot, _, _ in usage if kind == 0x13] != [0] or
                not _HERO_DEGAMMA.issubset(slot for kind, slot, _, _ in usage if kind == 1)):
            raise Unsupported('unexpected hero multisample bindings')
        degamma_slots, msaa_slot = _HERO_DEGAMMA, 11
    elif combat:
        degamma_slots, msaa_slot = combat
        slots = {slot for kind, slot, _, _ in usage if kind == 1}
        if (sampler != 'normal' or candidate_shapes is not None or
                any(kind == 0x15 for kind, *_ in usage) or not set(degamma_slots).issubset(slots)):
            raise Unsupported('unexpected combat sampler bindings')
        if msaa_slot is not None:
            direct = [s for kind, s, _, flags in usage if kind == 0 and flags & 1 and s == msaa_slot]
            tables = [s for kind, s, _, _ in usage if kind == 0x13]
            if (textures.get(msaa_slot) != 'texture2d' or
                    [v for s, v in declarations if s == msaa_slot] != [38] or
                    (direct, tables) not in (([msaa_slot], []), ([], [0]))):
                raise Unsupported('unexpected combat multisample bindings')

    def image_words(slot):
        words = _texture_words(textures.get(slot, 'texture2d'))
        if slot == msaa_slot:
            # GNM Color2DMsaa, log2(2) samples, identity mapping.
            words[3] = (14 << 28) | (1 << 16) | 0xfac
        return words

    if candidate_shapes is not None:
        # Conditional candidates are deliberately not entered into the
        # executable's semantic table. Their actual view is checked on draw.
        declared = {slot for kind, slot, _, flags in usage if kind == 0 and flags & 1}
        if (not isinstance(candidate_shapes, dict) or set(candidate_shapes) != declared or
                any(type(k) is not int or v not in ('texture2d', 'texture2darray', 'texturecube')
                    for k, v in candidate_shapes.items()) or
                any(kind in (0x13, 0x15) for kind, _, _, _ in usage)):
            raise Unsupported('invalid conditional image candidates')
        for slot, shape in candidate_shapes.items():
            if slot in textures and textures[slot] != shape:
                raise Unsupported('candidate conflicts with declared texture semantic')
            textures[slot] = shape

    user = [0] * 16
    eud = [0] * _TABLE_WORDS
    images = [0] * _TABLE_WORDS
    samplers = [0] * (64 * 4)
    occupied = set()
    image_table = False
    sampler_table = False
    eud_pointers = 0

    def place(reg, values):
        size = len(values)
        # A descriptor cannot straddle the hardware register/EUD boundary.
        if reg < 16:
            if reg + size > 16:
                raise Unsupported('descriptor straddles user data')
            storage, offset, tag = user, reg, 'u'
        else:
            storage, offset, tag = eud, reg - 16, 'e'
        if offset + size > len(storage):
            raise Unsupported('descriptor outside user data')
        keys = {(tag, offset + i) for i in range(size)}
        if occupied & keys:
            raise Unsupported('overlapping declared resources')
        occupied.update(keys)
        storage[offset:offset + size] = values

    for kind, slot, reg, flags in usage:
        if kind == 0:
            if flags & 1:
                place(reg, image_words(slot))
            else:
                # A common 16-byte constant/typed buffer candidate. Its full
                # specialization is rechecked against the real draw.
                place(reg, [0x10000, 16 << 16, 256, 0x77fac])
        elif kind == 1:
            bits = 1 << 20 if slot in degamma_slots else sampler_bits
            place(reg, [bits, 0, 0, 0])
        elif kind == 2:
            place(reg, [0x10000, 16 << 16, 256, 0x77fac])
        elif kind == 0x13:
            if image_table:
                raise Unsupported('multiple texture tables')
            image_table = True
            place(reg, [_IMAGES, 0])
            for index in range(64):
                # Unspecified slots are a 2D candidate and only usable if
                # the eventual live specialization independently agrees.
                images[index*8:index*8+8] = image_words(slot + index)
        elif kind == 0x15:  # GNM PtrSamplerTable, separate four-word descriptors
            if sampler_table or flags != 16 or slot >= 64:
                raise Unsupported('ambiguous or unsupported sampler table')
            sampler_table = True
            place(reg, [_SAMPLERS, 0])
            for index in range(64):
                samplers[index*4] = sampler_bits
        elif kind == 0x1b:
            eud_pointers += 1
            if eud_pointers > 1 or reg >= 16:
                raise Unsupported('ambiguous extended user-data pointer')
            place(reg, [_EUD, 0])
        else:
            raise Unsupported('unsupported resource usage type')
    if any(tag == 'e' for tag, _ in occupied) and eud_pointers != 1:
        raise Unsupported('extended user data has no unique pointer')
    return user, eud, images, samplers


def prebake(compiler: Path, job: dict, destination: Path) -> bytes:
    """Compile one WAD-derived fragment candidate to a serialized GCN shader.

    The caller must verify the linked WAD occurrence, both stage headers,
    executable semantics and footer, as complete_shaders.prepare does.  A
    result is only a *candidate*: the runtime must compare the original code,
    deserialize with the same GCN build and require full GCN compatibility on
    each draw before using it.  This routine never supplies guest game data.
    Optional job['fragment_mode'] may be a color name, or a dict with keys:
    color (unorm, srgb, depth, unorm-first, srgb-first), sampler (normal,
    degamma, degamma-unnorm), and samples (1, 2, 4, or 8). Missing keys select
    unorm, normal and 1; a color 'first' binds just the first exported target.
    """
    if not isinstance(job, dict):
        raise Unsupported('missing verified job')
    ident, tech = job.get('id'), job.get('technique')
    if (job.get('stage') != 'fragment' or not isinstance(ident, str) or
            not re.fullmatch('[0-9a-f]{16}', ident) or not int(ident, 16) or
            not isinstance(tech, dict) or tech.get('fragment') != ident or
            not isinstance(tech.get('vertex'), str) or
            not re.fullmatch('[0-9a-f]{16}', tech['vertex'])):
        raise Unsupported('missing or inconsistent linked technique')
    semantics = job.get('semantics')
    if not isinstance(semantics, dict):
        raise Unsupported('missing verified texture semantics')
    vs, ps, code = (job.get(name) for name in ('vs_header', 'ps_header', 'code'))
    inputs = _pixel_inputs(vs, ps)
    if (not isinstance(code, bytes) or not 12 <= len(code) <= 65536 or len(code) % 4 or
            struct.unpack_from('<I', code)[0] != 0xbeeb03ff or
            not len(code) <= (struct.unpack_from('<I', code, 4)[0] + 1)*8 <= 65536 or
            b'\x00\x00\x81\xbf' not in code):
        raise Unsupported('invalid GCN code bounds')
    for name, data in (('code_sha256', code), ('abi_sha256', ps[16:])):
        expected = job.get(name)
        if (not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected) or
                hashlib.sha256(data).hexdigest() != expected):
            raise Unsupported('shader bytes disagree with ' + name)
    mode = job.get('fragment_mode', {})
    hero_msaa = mode == HERO_MSAA
    combat = None
    if hero_msaa:
        if not hero_msaa_pair(job):
            raise Unsupported('unexpected hero multisample program')
        mode = 'srgb'
    elif mode == COMBAT_SRGB:
        combat = combat_material(job)
        if not combat:
            raise Unsupported('unexpected combat sampler program')
        mode = 'srgb'
    if isinstance(mode, str):
        mode = {'color': mode}
    if not isinstance(mode, dict) or set(mode) - {'color', 'sampler', 'samples'}:
        raise Unsupported('invalid fragment candidate mode')
    colors = {'unorm': 0, 'srgb': 1, 'depth': 2, 'unorm-first': 3, 'srgb-first': 4}
    color = mode.get('color', 'unorm')
    samples = mode.get('samples', 1)
    if (not isinstance(color, str) or color not in colors or type(samples) is not int or
            samples not in (1, 2, 4, 8)):
        raise Unsupported('unknown color or multisample candidate')
    user, eud, images, samplers = _candidate_memory(
        ps, tech, semantics, mode.get('sampler', 'normal'), job.get('fragment_texture_shapes'),
        hero_msaa=hero_msaa, combat=combat)
    params = b'G3SF' + struct.pack('<III', 3, colors[color], samples.bit_length()-1)
    params += struct.pack('<16I', *user)
    params += struct.pack('<32I', *(inputs + [0]*(32-len(inputs))))
    params += struct.pack('<' + 'I'*len(eud), *eud)
    params += struct.pack('<' + 'I'*len(images), *images)
    params += struct.pack('<' + 'I'*len(samplers), *samplers)
    destination = Path(destination)
    if not destination.is_dir() or any(destination.iterdir()):
        raise ValueError('prebake destination must be an empty existing directory')
    paths = [destination / name for name in ('ps.header', 'code.bin', 'job.bin', 'shader.gcns')]
    for path, value in zip(paths, (ps, code, params)):
        path.write_bytes(value)
    try:
        result = subprocess.run([str(compiler), '--prebake', str(paths[0]), str(paths[1]),
                                 ident, str(paths[2]), str(paths[3])],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unsupported('GCN prebake could not complete') from error
    if result.returncode:
        raise Unsupported(result.stderr.decode('utf-8', 'replace').strip() or 'GCN prebake failed')
    try:
        data = paths[3].read_bytes()
    except OSError as error:
        raise Unsupported('GCN prebake returned no shader') from error
    if len(data) < 16 or data[:4] != b'GCNS':
        raise Unsupported('invalid serialized GCN shader')
    return data
