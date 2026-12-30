#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify deserialized GCN objects and the paired iPhone AIR resource layouts.

The caller supplies the requirements from shader_requirements.load and the
fresh result of prebake_index.inspect(..., reflect=True) for this same span.
The host checker re-reads the actual indexed payloads, checks their hashes,
and restores them with the supplied PS4Recomp GCN library. This is an offline
consistency check, not live draw, device, performance, or shader-math proof.
"""
from collections import Counter
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

import metal_exports
import prebake_index as index

HERE = Path(__file__).resolve().parent
_SHAPES = {8:'texture2d', 9:'texture2d', 10:'texture3d', 11:'texture2d_array',
           12:'texture2d_array', 13:'texture2d_array', 14:'texture2d_ms',
           15:'texture2d_ms_array'}
_STAGES = ((0, 0, 'fragment'), (1, 3, 'vertex'), (6, 5, 'compute'), (0, 0, 'fragment'))


def _fail(message):
    raise ValueError('Prebake verification: ' + message)


def _bindings(value):
    """AIR may have integer keys in memory or string keys after JSON."""
    return {int(k): v for k, v in value.items()}


def _check_index(image, offset, length, requirements, bank):
    if not isinstance(offset, int) or not isinstance(length, int) or offset < 0 or length <= 0:
        _fail('invalid image span')
    with image.open('rb') as f:
        f.seek(offset)
        data = f.read(index.HEADER.size)
        if len(data) != index.HEADER.size:
            _fail('truncated index header')
        magic, req, nroute, nobj = index.HEADER.unpack(data)
        if (magic != index.MAGIC or req.hex() != requirements.get('sha256') or
                req.hex() != bank.get('requirements_sha256') or
                nroute != bank.get('routes') or nobj != len(bank.get('objects', ())) or
                not 0 < nobj <= nroute <= index.MAX_RECORDS):
            _fail('index header differs from the independent requirements or inspection')
        remaining = length-index.HEADER.size
        if nroute * index.ROUTE.size > remaining:
            _fail('truncated index routes')
        counts = [0] * nobj
        last = (0, 0)
        # Compare the actual route list to the inspection, without duplicating
        # all route strings in memory. ROUTE is sorted by (ID, object index).
        for _ in range(nroute):
            raw = f.read(index.ROUTE.size)
            if len(raw) != index.ROUTE.size:
                _fail('truncated index routes')
            ident, obj, reserved = index.ROUTE.unpack(raw)
            if not ident or reserved or obj >= nobj or (ident, obj) <= last:
                _fail('invalid index route')
            ids = bank['objects'][obj]['ids']
            pos = counts[obj]
            if pos >= len(ids) or ids[pos] != f'{ident:016x}':
                _fail('inspected routes differ from the image')
            counts[obj] += 1
            last = ident, obj
        if any(n != len(item['ids']) for n, item in zip(counts,bank['objects'])):
            _fail('inspected route count differs from the image')


def _compute_access(image, offset, length, location, size, digest, expected):
    if location < 0 or size <= 0 or location + size > length:
        _fail('compute library is outside the image')
    with image.open('rb') as f:
        f.seek(offset + location)
        data = f.read(size)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        _fail('compute library changed during verification')
    actual = metal_exports.inspect_library(data, with_access=True).get('g3_live')
    if not actual:
        _fail('compute AIR entry is missing')
    access = actual.pop('access', {})
    # Both versions describe the same actual library. Normalize JSON keys.
    normalized = lambda row: {**row, 'textures': _bindings(row['textures']),
                              'buffer_names': _bindings(row.get('buffer_names', {})),
                              'unused': {k: sorted(map(int,v)) for k,v in row.get('unused',{}).items()}}
    if normalized(actual) != normalized(expected):
        _fail('compute AIR differs from the paired reflection')
    return {k: _bindings(v) for k,v in access.items()}


def _verify_rows(rows, image, offset, length, requirements, bank):
    programs, objects, bindings = requirements['programs'], bank['objects'], bank['bindings']
    counts, omitted, explicitly_unused, stages = Counter(), Counter(), Counter(), Counter()
    serializations, libraries, access_cache = set(), set(), {}
    seen = routes = 0
    for seen, line in enumerate(rows, 1):
        fields = line.rstrip('\n').split('\t')
        if len(fields) != 24 or int(fields[0]) != seen-1 or seen > len(objects):
            _fail('malformed or incomplete host checker output')
        obj = objects[seen-1]
        owner, stage, hw, sw, actual_owner = fields[1], int(fields[2]), int(fields[3]), int(fields[4]), fields[5]
        code, nb, ni, ns, na, flat = map(int, fields[6:12])
        buffers = [] if fields[12] == '-' else [tuple(map(int, v.split(':'))) for v in fields[12].split(',')]
        images = [] if fields[13] == '-' else [tuple(map(int, v.split(':'))) for v in fields[13].split(',')]
        raw, lib, codehash = fields[14:17]
        threads = list(map(int,fields[17:20]))
        location, size = map(int,fields[20:22])
        inactive = int(fields[23])
        if (not 0 <= ns <= 16 or not 0 <= inactive < (1 << ns) or
                (inactive and stage != index.SINGLE_FRAGMENT)):
            _fail(f'invalid inactive sampler mask at object {seen-1}')
        if (not 0 <= stage < len(_STAGES) or (hw, sw, obj['stage']) != _STAGES[stage] or
                (stage == index.SINGLE_FRAGMENT) != obj.get('single_sample', False) or
                fields[22] != '-' or owner != obj['owner'] or owner != actual_owner or
                code != obj['length'] or raw != obj['gcn'] or lib != obj['library'] or
                codehash != obj['code_sha256'] or len(buffers) != nb or len(images) != ni):
            _fail(f'GCN identity, stage, payload or class mismatch at object {seen-1}')
        serializations.add(raw)
        libraries.add((location, size, lib))
        stages[obj['stage']] += 1
        origin = programs.get(owner)
        if not origin or not origin.get('abi_sha256') or owner not in obj['ids']:
            _fail(f'missing owner requirements for {owner}')
        for ident in obj['ids']:
            routes += 1
            target = programs.get(ident)
            if (not target or any(obj[k] != target[k] for k in ('stage','length','code_sha256')) or
                    any(target.get(k) != origin.get(k) for k in
                        ('stage','length','code_sha256','abi_sha256','inputs_sha256','usage'))):
                _fail(f'requirement route disagrees for {ident}')
            if stage == 2 and target.get('threads') != threads:
                _fail(f'compute thread dimensions disagree for {ident}')
        signature = bindings.get(lib)
        if not signature or signature.get('stage') != obj['stage']:
            _fail(f'missing paired AIR entry for {owner}')
        textures = _bindings(signature['textures'])
        unused = {k:set(map(int,v)) for k,v in signature.get('unused',{}).items()}
        for kind in ('texture','sampler','buffer'):
            explicitly_unused[kind] += len(unused.get(kind, ()))
        for kind, expected, actual in (
                ('texture', set(range(ni)), set(textures)),
                ('sampler', set(range(ns)), set(map(int,signature['samplers']))),
                ('buffer', set(range(1,nb+1)), set(map(int,signature['buffers']))-{0,25,28})):
            counts[kind+'_gcn'] += len(expected)
            counts[kind+'_air'] += len(actual)
            if actual-expected:
                _fail(f'AIR {kind} binding outside GCN layout for {owner}')
            for slot in expected-actual:
                if kind == 'buffer' and stage == 1 and buffers[slot-1][0] == 6:
                    omitted['vertex_clip_plane_buffer'] += 1
                elif kind == 'sampler' and inactive & (1 << slot):
                    counts['sampler_inactive_in_spirv'] += 1
                else:
                    omitted[kind] += 1
        single = stage == index.SINGLE_FRAGMENT
        if single and not any(image[0] == 14 for image in images):
            _fail(f'single-sample library without a guest MSAA texture for {owner}')
        for slot, actual in textures.items():
            shape = images[slot][0]
            expected = 'texture2d' if single and shape == 14 else _SHAPES.get(shape)
            if expected != actual:
                _fail(f'AIR texture type differs from GCN at {owner} slot {slot}')
        if 28 in signature['buffers'] and stage != 1:
            _fail(f'nonvertex AIR contains a viewport buffer for {owner}')
        if stage == 2:
            if lib not in access_cache:
                access_cache[lib] = _compute_access(image, offset, length, location, size, lib, signature)
            access = access_cache[lib]
            for slot in textures:
                mode = access.get('texture',{}).get(slot)
                if images[slot][3] and mode not in ('write','read_write'):
                    _fail(f'compute texture write access disagrees for {owner}')
                if not images[slot][3] and mode not in ('read','read_write','sample'):
                    _fail(f'compute texture read access disagrees for {owner}')
            for slot in set(map(int,signature['buffers'])) & set(range(1,nb+1)):
                if buffers[slot-1][2] and access.get('buffer',{}).get(slot) not in ('write','read_write'):
                    _fail(f'compute buffer write access disagrees for {owner}')
    if seen != len(objects) or routes != bank['routes'] or len(libraries) != bank['libraries']:
        _fail('incomplete objects, routes or library set')
    return dict(objects=seen, distinct_serializations=len(serializations), routes=routes,
                libraries=len(libraries), stages=dict(stages), counts=dict(counts),
                compiler_omitted_arguments=dict(omitted), air_explicitly_unused=dict(explicitly_unused))


def verify(deps: Path, image: Path, offset: int, length: int, requirements: dict, bank: dict) -> dict:
    """Verify a freshly inspected image span. Raise ValueError on inconsistency."""
    try:
        return _verify(deps, image, offset, length, requirements, bank)
    except (KeyError, IndexError, OSError, TypeError, struct.error, subprocess.SubprocessError) as exc:
        raise ValueError(f"Invalid or unreadable GCN specialization evidence: {exc}") from exc


def _verify(deps, image, offset, length, requirements, bank):
    deps, image = Path(deps), Path(image)
    _check_index(image,offset,length,requirements,bank)
    compiler = shutil.which('clang++')
    inc = deps/'ps4-native-mac/3rdparty/gcn-recompiler/include'
    library = deps/'shaders-macosx/gcn/libgcn_recompiler.a'
    cross = deps/'spirv-cross'
    core = deps/'shaders-macosx/cross/libspirv-cross-core.a'
    if not compiler or not (inc/'gcn_recompiler.h').is_file() or not library.is_file():
        _fail('the pinned host GCN compiler or headers are missing')
    if not (cross/'spirv_cross.hpp').is_file() or not core.is_file():
        _fail('the pinned host SPIRV-Cross core or headers are missing')
    with tempfile.TemporaryDirectory(prefix='g3-verify-prebake-') as d, tempfile.TemporaryFile(mode='w+t') as errors:
        exe = Path(d)/'verify-prebake'
        cmd = [compiler,'-std=c++20','-O2','-I',str(HERE),'-I',str(inc),'-I',str(cross),
               str(HERE/'VerifyPrebake.cpp'),str(library),str(core),'-lz','-o',str(exe)]
        build = subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        if build.returncode:
            _fail('cannot compile host checker: '+build.stderr[-2000:])
        process = subprocess.Popen([str(exe),str(image),str(offset),str(length)],
                                   stdout=subprocess.PIPE,stderr=errors,text=True)
        try:
            result = _verify_rows(process.stdout,image,offset,length,requirements,bank)
            if process.wait() != 0:
                errors.seek(0)
                _fail('host checker failed: '+errors.read()[-2000:])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
    return result
