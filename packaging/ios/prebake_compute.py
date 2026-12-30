#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Create guarded Metal 4 compute candidates from a verified local executable.

Candidate resource descriptors are synthetic. A candidate is usable only
when the exact live code and the GCN specialization comparator both match.
No captured state, guest executable or game-derived output belongs in Git.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import embedded_shaders as embedded
import prebake_index as index
from prebake_metal import PrebakeMetal
from play_deps import shader_libraries
import shader_requirements as requirements

HERE = Path(__file__).resolve().parent
PROGRAMS = frozenset(('2bde139b5f05c855', '2bde139b7eb5f0b2', '40e31a6e952b7ec1'))


def build(deps, out):
    deps, out = Path(deps), Path(out)
    host = deps/'shaders-macosx/gcn/gcn_build_id.h'
    target = deps/'shaders-iphoneos/gcn/gcn_build_id.h'
    if host.read_bytes() != target.read_bytes():
        raise ValueError('Host and iPhone GCN serialization IDs differ')
    out.mkdir(parents=True, exist_ok=True)
    executable = out/'g3-static-compute'
    subprocess.run(['xcrun', '-sdk', 'macosx', 'clang++', '-std=c++23', '-O2',
                    '-I', deps/'ps4-native-mac/3rdparty/gcn-recompiler/include',
                    '-I', deps/'spirv-cross', HERE/'gcn_static_compute.cpp',
                    *shader_libraries(deps, 'macosx'), '-lz', '-o', executable], check=True)
    return executable


def compute_jobs(recovered):
    jobs = {}
    for group in recovered['groups']:
        for row in group['rows']:
            for item in row:
                if item['id'] not in PROGRAMS:
                    continue
                if len(row) != 1 or item['stage'] != 4:
                    raise ValueError('Unexpected linked compute row')
                prior = jobs.get(item['id'])
                if prior is not None and (prior['code'] != item['code'] or prior['header'] != item['header']):
                    raise ValueError('Conflicting embedded compute definitions')
                jobs[item['id']] = item
    if set(jobs) != PROGRAMS:
        raise ValueError('Incomplete embedded compute programs')
    return jobs


def run(eboot, requirement_file, deps, out):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    required = requirements.load(Path(requirement_file), requirements.SCHEMA)
    recovered = embedded.recover(Path(eboot).read_bytes(), required)
    jobs = compute_jobs(recovered)
    metal = PrebakeMetal(out/'metal')
    objects = []
    with tempfile.TemporaryDirectory(dir=out) as folder:
        work = Path(folder)
        compiler = build(deps, work/'compiler')
        for ident, job in sorted(jobs.items()):
            header, code = work/(ident+'.header'), work/(ident+'.code')
            blob, msl = work/(ident+'.gcns'), work/(ident+'.metal')
            header.write_bytes(job['header'])
            code.write_bytes(job['code'])
            if hashlib.sha256(job['code']).hexdigest() != job['code_sha256']:
                raise ValueError('Embedded compute code changed')
            subprocess.run([compiler, header, code, ident, blob, msl], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            data = blob.read_bytes()
            if not data.startswith(b'GCNS') or len(data)>index.MAX_PAYLOAD:
                raise ValueError('Invalid serialized compute candidate')
            digest = index.sha(data)
            storage = out/'gcn'/f'{digest.hex()}.gcns'
            storage.parent.mkdir(parents=True, exist_ok=True)
            if storage.exists() and index.sha(storage.read_bytes()) != digest:
                raise ValueError('Conflicting compute candidate')
            if not storage.exists():
                with tempfile.NamedTemporaryFile(dir=storage.parent, delete=False) as stream:
                    stream.write(data)
                    temporary = Path(stream.name)
                os.replace(temporary, storage)
            library = metal.compile(msl.read_bytes(), 'compute')
            lib_sha = index.sha(library.read_bytes())
            key = hashlib.sha256(digest + lib_sha).hexdigest()
            objects.append(dict(id=ident, ids=[ident], stage='compute', key=key,
                                blob=storage, library=library, blob_sha=digest, lib_sha=lib_sha,
                                length=len(job['code']), code_sha256=job['code_sha256']))
    index.write(out/'compute.bin', required['sha256'], objects)
    records = [{**o, 'blob': str(o['blob']), 'library': str(o['library']),
                'blob_sha': o['blob_sha'].hex(), 'lib_sha': o['lib_sha'].hex()} for o in objects]
    report = {'schema': 'g3-compute-candidates-v1', 'eboot_sha256': required['eboot_sha256'],
              'requirements_sha256': required['sha256'], 'records': records,
              'limitation': 'Synthetic candidates require live exact-code and GCN compatibility checks.'}
    (out/'compute.json').write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--eboot', type=Path, required=True)
    parser.add_argument('--requirements', type=Path, required=True)
    parser.add_argument('--deps', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    report = run(args.eboot, args.requirements, args.deps, args.out)
    print(f"Produced {len(report['records'])} guarded compute candidates")


if __name__ == '__main__':
    main()
