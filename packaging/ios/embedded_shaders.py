# SPDX-License-Identifier: GPL-2.0-or-later
"""Recover linked executable shaders without compiler output or captured state.

CUSA01740 stores some stage headers apart from their programs, grouped in
writable ELF tables. A table's common code base is not stored in the table.
Resolve it against the independently inventoried executable programs, then
require a unique, non-overlapping assignment covering every embedded program.
A recovered pair proves the linked headers, not any draw-time resource state.
"""
from collections import Counter
import hashlib
import struct

import shader_inventory as inventory
import shader_requirements as requirements

_MAX_GROUPS = 64
_MAX_SEARCH = 100000
_MAX_PROGRAMS = 4096


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _num(data, at):
    return struct.unpack_from('<I', data, at)[0]


def _segments(elf, segments):
    rows = []
    for p in segments:
        if p['type'] != 1 or not p['filesz']:
            continue
        start, end = p['offset'], p['offset'] + p['filesz']
        if start < 0 or end > len(elf) or p['vaddr'] < 0:
            raise ValueError('Invalid ELF load segment')
        rows.append(p)
    if not rows:
        raise ValueError('No ELF load segments')
    for i, p in enumerate(rows):
        for q in rows[:i]:
            if (p['offset'] < q['offset'] + q['filesz'] and
                    q['offset'] < p['offset'] + p['filesz'] or
                    p['vaddr'] < q['vaddr'] + q['filesz'] and
                    q['vaddr'] < p['vaddr'] + p['filesz']):
                raise ValueError('Ambiguous ELF load segments')
    return rows


def _rva(segments, offset, size=1):
    choices = [p['vaddr'] + offset - p['offset'] for p in segments
               if p['offset'] <= offset and offset + size <= p['offset'] + p['filesz']]
    if len(choices) != 1:
        raise ValueError('Embedded data outside a unique ELF load segment')
    return choices[0]


def _embedded_programs(raw, elf, segments, required):
    files = [f for f in required['files'] if f['path'] == 'eboot.bin']
    if len(files) != 1 or files[0]['size'] != len(raw) or files[0]['sha256'] != _sha(raw):
        raise ValueError('Executable disagrees with independently inventoried file')
    wanted = {}
    for ident, program in required['programs'].items():
        for site in program['sites']:
            if site['file'] == 'eboot.bin':
                if ident in wanted or site['offset'] in wanted.values():
                    raise ValueError('Duplicate executable program identity or site')
                wanted[ident] = site['offset']
    if not wanted or len(wanted) > _MAX_PROGRAMS:
        raise ValueError('Invalid executable program count')
    conflicts = {entry['id'] for entry in required.get('conflicts', [])}
    if conflicts.intersection(wanted):
        raise ValueError('Conflicting executable program identity')
    found, found_ids = {}, set()
    for ident, offset, size, stage, codehash in inventory.sc.programs(raw):
        name = f'{ident:016x}'
        if name in found_ids or wanted.get(name) != offset or stage not in inventory.STAGES:
            raise ValueError('Unexpected or duplicate executable program')
        found_ids.add(name)
        program = required['programs'][name]
        footer = offset + 8 * (1 + _num(raw, offset + 4))
        count, slots = raw[footer + 12:footer + 14]
        first = footer - (count + slots) * 4
        if (first < offset + size or program['stage'] != inventory.STAGES[stage] or
                program['length'] != size or program['code_sha256'] != codehash or
                program['inputs_sha256'] != _sha(raw[offset + size:footer])):
            raise ValueError('Executable program disagrees with independent inventory')
        payload = raw[offset:footer + 28]
        at = elf.find(payload)
        if at < 0 or elf.find(payload, at + 1) >= 0:
            raise ValueError('Executable program is absent or ambiguous in ELF segments')
        rva = _rva(segments, at, len(payload))
        if rva in found:
            raise ValueError('Duplicate executable program address')
        found[rva] = dict(id=name, stage=stage, offset=offset, code_rva=rva,
                          length=len(payload), code=raw[offset:offset + size],
                          code_sha256=codehash, input_sha256=program['inputs_sha256'],
                          usage=[list(x) for x in struct.iter_unpack('4B', raw[first:first + 4*slots])])
    if {v['id'] for v in found.values()} != set(wanted):
        raise ValueError('Executable program inventory is incomplete')
    return found


def _table(elf, base, end, segments):
    """Parse one structural table, or return None when the bytes are not one."""
    if base + 8 > end:
        return None
    count = _num(elf, base)
    if not 1 <= count <= 255 or base + 4 * (count + 1) > end or _num(elf, base + 4) != 4 * (count + 1):
        return None
    rows = []
    for n in range(count):
        at = base + _num(elf, base + 4 + n * 4)
        if (at % 4 or at + 32 > end or at < base + 4 or _num(elf, at) != 1 or
                _num(elf, at + 4) != at + 8 - base or any(elf[at + 16:at + 32])):
            return None
        row = []
        ptrs = (_num(elf, at + 8), _num(elf, at + 12))
        for pos, page in enumerate(ptrs):
            if not page:
                if pos == 0:
                    return None
                continue
            header = base + page + 4
            if page % 4 or header < base + 4 or header + 40 > end or _num(elf, header + 12) != 0xffffffff:
                return None
            capacity = _num(elf, header - 4) * 4
            if capacity < 40 or header + capacity > end:
                return None
            stage = (0 if ptrs[1] else 4) if pos == 0 else 1
            fixed = 60 if stage == 0 else 40
            if header + fixed > end:
                return None
            count = elf[header + 3]
            length = fixed + 4 * count
            if stage == 0:
                length += 2 * elf[header + 56]
            elif stage == 1:
                length += 4 * elf[header + 36] + 2 * elf[header + 37]
            length = (length + 3) & ~3
            if length > capacity or header + length > end:
                return None
            usage = [list(x) for x in struct.iter_unpack('4B', elf[header + fixed:header + fixed + 4*count])]
            raw_header = bytes(elf[header:header + length])
            hdr = bytearray(raw_header)
            relative_page = _num(elf, header + 8) * 256
            # The native compiler adapter expects WAD-relative header size in
            # this field. It is not part of the GNM register/usage ABI.
            struct.pack_into('<I', hdr, 8, len(hdr))
            entry = dict(stage=stage, length=_num(elf, header) & 0x7fffff,
                         header_rva=_rva(segments, header, length),
                         page=relative_page, raw_header=raw_header, header=bytes(hdr), usage=usage)
            if stage == 4:
                entry['threads'] = list(struct.unpack_from('<3I', elf, header + 24))
                if any(not 1 <= x <= 1024 for x in entry['threads']):
                    return None
            row.append(entry)
        rows.append(row)
    return rows


def _candidate_groups(elf, segments, programs):
    tables = {}
    for segment in segments:
        if not segment['flags'] & 2:
            continue
        end = segment['offset'] + segment['filesz']
        for base in range((segment['offset'] + 3) & ~3, end - 7, 4):
            rows = _table(elf, base, end, segments)
            if rows is None:
                continue
            table_rva = _rva(segments, base)
            options = []
            for code_base in programs:
                mapped = []
                for row in rows:
                    resolved = []
                    for entry in row:
                        p = programs.get(code_base + entry['page'])
                        if (p is None or p['stage'] != entry['stage'] or p['length'] != entry['length'] or
                                p['usage'] != entry['usage']):
                            break
                        resolved.append({**p, **entry})
                    if len(resolved) != len(row):
                        break
                    mapped.append(resolved)
                if len(mapped) == len(rows):
                    options.append(dict(table_rva=table_rva, base_rva=code_base, rows=mapped))
            tables[table_rva] = options
    if not tables or len(tables) > _MAX_GROUPS or any(not options for options in tables.values()):
        raise ValueError('Unresolved or excessive embedded shader tables')
    return tables


def _solve(tables, programs):
    expected = {p['id'] for p in programs.values()}
    remaining = sorted(tables, key=lambda key: (len(tables[key]), key))
    solutions = []
    budget = _MAX_SEARCH

    def walk(index, used, chosen):
        nonlocal budget
        budget -= 1
        if budget < 0:
            raise ValueError('Embedded assignment search exceeded its bound')
        if len(solutions) > 1:
            return
        if index == len(remaining):
            if used == expected:
                solutions.append(list(chosen))
            return
        for option in tables[remaining[index]]:
            ids = {item['id'] for row in option['rows'] for item in row}
            if ids & used:
                continue
            walk(index + 1, used | ids, chosen + [option])

    walk(0, set(), [])
    if len(solutions) != 1:
        raise ValueError(f'Expected one complete embedded assignment, found {len(solutions)}')
    return sorted(solutions[0], key=lambda group: group['table_rva'])


def recover(raw, required):
    """Return verified linked rows, including header bytes and compute threads.

    ``required`` must come from requirements.load(..., requirements.SCHEMA).
    The entire executable, file inventory and semantics are independently
    rechecked before reconstructing headers. No captured inputs are consulted.
    """
    if (_sha(raw) != required['eboot_sha256'] or
            requirements.semantics(raw) != required['semantics']):
        raise ValueError('Wrong executable or semantics')
    elf, _, segments, _, _ = requirements.parse_self(raw)
    segments = _segments(elf, segments)
    programs = _embedded_programs(raw, elf, segments, required)
    tables = _candidate_groups(elf, segments, programs)
    groups = _solve(tables, programs)
    return dict(groups=groups, program_count=len(programs),
                candidate_counts={hex(k): len(v) for k, v in sorted(tables.items())})


def summary(recovered):
    """Return a JSON-safe account without including protected shader bytes."""
    groups = []
    counts = Counter()
    for group in recovered['groups']:
        rows = []
        for row in group['rows']:
            stages = []
            for item in row:
                stage = inventory.STAGES[item['stage']]
                counts[stage] += 1
                out = dict(id=item['id'], stage=stage, header_rva=hex(item['header_rva']),
                           code_rva=hex(item['code_rva']), code_sha256=item['code_sha256'],
                           abi_sha256=_sha(item['header'][16:]), usage=item['usage'])
                if 'threads' in item:
                    out['threads'] = item['threads']
                stages.append(out)
            rows.append(stages)
        groups.append(dict(table_rva=hex(group['table_rva']), base_rva=hex(group['base_rva']), rows=rows))
    return dict(program_count=recovered['program_count'], stage_occurrences=dict(counts),
                candidate_counts=recovered['candidate_counts'], groups=groups)


def by_id(recovered):
    """Index every program while preserving each header and paired-stage occurrence."""
    result = {}
    for group in recovered['groups']:
        for row in group['rows']:
            for item in row:
                common = {k: item[k] for k in ('id', 'stage', 'offset', 'code_rva',
                                                 'code', 'code_sha256', 'input_sha256', 'usage')}
                if item['id'] in result:
                    if any(result[item['id']][k] != v for k, v in common.items()):
                        raise ValueError('Conflicting embedded program occurrences')
                else:
                    result[item['id']] = dict(common, occurrences=[])
                occurrence = dict(table_rva=group['table_rva'], base_rva=group['base_rva'],
                                  header_rva=item['header_rva'], raw_header=item['raw_header'],
                                  header=item['header'], linked_ids=[x['id'] for x in row if x is not item])
                if 'threads' in item:
                    occurrence['threads'] = item['threads']
                result[item['id']]['occurrences'].append(occurrence)
    if len(result) != recovered['program_count']:
        raise ValueError('Incomplete embedded program index')
    return result
