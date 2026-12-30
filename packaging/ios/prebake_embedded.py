#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build guarded Metal 4 candidates from linked, executable-embedded shaders.

Input slots come from the original headers. Unknown vertex formats and image
dimensions are bounded candidate choices, never asserted as live state. The
runtime must compare the original code and full GCN specialization on draw.
No WAD recompilation, captured state, or shader substitution is performed.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import importlib
import itertools
import json
from pathlib import Path
import struct
import subprocess
import tempfile

import complete_shaders as batch
import embedded_shaders as embedded
import prebake_index as index
import prebake_shaders as prebake
from prebake_metal import PrebakeMetal


def candidates(recovered, semantics):
    """Propose bounded layouts for the slots declared by each linked header."""
    tasks, unsupported = {}, {}
    for group in recovered['groups']:
        for row in group['rows']:
            if len(row) != 2:
                continue  # compute is handled by its own compiler
            ps, vs = row
            if ps['stage'] != 0 or vs['stage'] != 1:
                raise ValueError('Unexpected embedded graphics stage pair')
            for stage, item in (('fragment', ps), ('vertex', vs)):
                ident = item['id']
                if stage == 'fragment' and any(kind in (0x13, 0x15) for kind, _, _, _ in ps['usage']):
                    unsupported.setdefault(ident, set()).add('Indirect image or sampler table is not enumerated')
                    continue
                technique = dict(vertex=vs['id'], fragment=ps['id'])
                base_job = dict(id=ident, stage=stage, vs_header=vs['header'], ps_header=ps['header'],
                                code=item['code'], code_sha256=item['code_sha256'],
                                abi_sha256=hashlib.sha256(item['header'][16:]).hexdigest(),
                                semantics=semantics)
                if stage == 'vertex':
                    header = vs['header']
                    first, count = 40 + 4 * header[3], header[36]
                    attrs = [tuple(header[first+4*i:first+4*i+4]) for i in range(count)]
                    slots = [a[0] for a in attrs]
                    if len(set(slots)) != len(slots) or any(a[2] not in (1, 2, 3, 4) for a in attrs):
                        unsupported.setdefault(ident, set()).add('Unsupported vertex semantic slots or component count')
                        continue
                    # Start with the declared component counts, plus uniform
                    # Float2/3/4 alternatives. "source" is unused for these
                    # non-rigid jobs; it is not asserted as a game semantic.
                    variants = sorted({tuple(a[2] for a in attrs)} |
                                      {tuple([n] * count) for n in (2, 3, 4)})
                    jobs = []
                    for counts in variants:
                        vertices = [[slot, 0, (2 << 2) | (n - 1)] for slot, n in zip(slots, counts)]
                        description = {'vertex_float_components': dict(zip(map(str, slots), counts))}
                        jobs.append((dict(base_job, technique=dict(technique, vertices=vertices)), description))
                else:
                    slots = sorted({slot for kind, slot, _, flags in ps['usage'] if kind == 0 and flags & 1})
                    if len(slots) > 4:
                        unsupported.setdefault(ident, set()).add('Too many image slots for bounded candidates')
                        continue
                    jobs = []
                    for shapes in itertools.product(('texture2d', 'texture2darray', 'texturecube'), repeat=len(slots)):
                        candidate = dict(zip(slots, shapes))
                        description = {'texture_shape_candidates': {str(k): v for k, v in candidate.items()}}
                        jobs.append((dict(base_job, technique=dict(technique, textures=[]),
                                          fragment_texture_shapes=candidate), description))
                modes = ['full'] if stage == 'vertex' else ['unorm']
                if stage == 'fragment' and struct.unpack_from('<I', ps['header'], 28)[0]:
                    modes.append('srgb')
                for job, description in jobs:
                    for mode in modes:
                        # Keep distinct linked headers, modes and candidates.
                        key = (ident, vs['header'], ps['header'], mode, batch.compact(description))
                        tasks[key] = (job, mode, description)
    return list(tasks.values()), {k: sorted(v) for k, v in unsupported.items()}


def run(args):
    args.out.mkdir(parents=True, exist_ok=True)
    required = batch.requirements.load(args.requirements, batch.requirements.SCHEMA)
    eboot = args.eboot.read_bytes()
    recovered = embedded.recover(eboot, required)
    tasks, unsupported = candidates(recovered, required['semantics'])
    expected = {item['id'] for group in recovered['groups'] for row in group['rows']
                for item in row if item['stage'] in (0, 1)}
    if not tasks:
        raise ValueError('No eligible embedded graphics candidates')
    metal = PrebakeMetal(args.out/'metal')
    successes, failed = [], {}
    with tempfile.TemporaryDirectory(dir=args.out) as directory:
        work = Path(directory)
        source = prebake.bridge(args.deps, work)
        adapters = {}
        for stage in sorted({job['stage'] for job, _, _ in tasks}):
            module = importlib.import_module('static_' + stage)
            compiler = module.build(args.deps/'ps4-native-mac', args.deps/'shaders-macosx/gcn', work/stage)
            adapters[stage] = module, compiler

        def compile_one(task):
            original, mode, description = task
            job = dict(original, eboot=eboot, **{original['stage'] + '_mode': mode})
            module, compiler = adapters[job['stage']]
            with tempfile.TemporaryDirectory(dir=work) as folder:
                blob = module.prebake(compiler, job, Path(folder))
            if not isinstance(blob, bytes) or not blob.startswith(b'GCNS') or len(blob) > index.MAX_PAYLOAD:
                raise ValueError('Invalid serialized GCN candidate')
            blob_sha = index.sha(blob)
            store = args.out/'gcn'/f'{blob_sha.hex()}.gcns'
            store.parent.mkdir(parents=True, exist_ok=True)
            if store.exists() and index.sha(store.read_bytes()) != blob_sha:
                raise ValueError('Conflicting GCN cache entry')
            if not store.exists():
                with tempfile.NamedTemporaryFile(dir=store.parent, delete=False) as stream:
                    stream.write(blob)
                    temp = Path(stream.name)
                temp.replace(store)
            library = metal.compile(source(blob, job), job['stage'])
            key = batch.digest(batch.compact([job['id'], mode, blob_sha.hex(),
                                               index.sha(library.read_bytes()).hex()]).encode())
            return dict(id=job['id'], stage=job['stage'], ids=[job['id']], key=key,
                        mode=mode, blob=store, library=library, blob_sha=blob_sha,
                        lib_sha=index.sha(library.read_bytes()), length=len(job['code']),
                        code_sha256=job['code_sha256'], candidate=description)

        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            pending = {executor.submit(compile_one, task): task for task in tasks}
            for future in as_completed(pending):
                job, mode, description = pending[future]
                try:
                    successes.append(future.result())
                except (ValueError, OSError, subprocess.CalledProcessError) as exc:
                    # Compiler diagnostics are reported per stage and mode.
                    detail = getattr(exc, 'stderr', None)
                    if isinstance(detail, bytes):
                        detail = detail.decode(errors='replace')
                    partner = job['technique']['fragment' if job['stage'] == 'vertex' else 'vertex']
                    label = mode + '/' + partner + '/' + batch.compact(description)
                    failed.setdefault(job['id'], {})[label] = (detail or str(exc))[-1200:]
                done = len(successes) + sum(map(len, failed.values()))
                if done in (1, 25, len(tasks)) or done % 100 == 0:
                    print('Embedded graphics:', done, '/', len(tasks), 'compiled:', len(successes), flush=True)
    covered = {obj['id'] for obj in successes}
    unresolved = {ident: unsupported.get(ident, []) + list(failed.get(ident, {}).values())
                  for ident in sorted(expected - covered)}
    if successes:
        index.write(args.out/'embedded.bin', required['sha256'], successes)
        with (args.out/'embedded.bin').open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    else:
        digest = None
    report = dict(schema='g3-embedded-prebake-v1', requirements_sha256=required['sha256'],
                  eboot_sha256=required['eboot_sha256'], sha256=digest,
                  status='partial' if unresolved or failed else 'candidates-produced',
                  graphics_programs=len(expected), candidate_jobs=len(tasks), objects=len(successes),
                  ids=dict(Counter(obj['stage'] for obj in {x['id']: x for x in successes}.values())),
                  modes=dict(Counter(obj['mode'] for obj in successes)), unresolved=unresolved,
                  partial_modes={k: v for k, v in failed.items() if k in covered},
                  variants=[dict(id=x['id'], stage=x['stage'], mode=x['mode'], candidate=x['candidate'],
                                 gcn_sha256=x['blob_sha'].hex(), metal_sha256=x['lib_sha'].hex())
                            for x in sorted(successes, key=lambda x: (x['id'], x['key']))],
                  limitations=['Candidates require exact program and live GCN specialization checks',
                               'Vertex formats and texture dimensions are conditional candidate choices'])
    (args.out/'embedded.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'variants'}, sort_keys=True),
          flush=True)
    return 0 if successes else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('requirements', 'eboot', 'deps', 'out'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
