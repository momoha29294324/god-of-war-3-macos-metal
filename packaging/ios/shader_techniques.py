# SPDX-License-Identifier: GPL-2.0-or-later
"""Static WAD technique vectors. No regional EBOOT addresses or capture input.

Adapted from OlympusPort e172f79 tools/aot/contrato.cpp (ScanWad, Technique,
Header), itself based on cuesta4/GOW3rehooked's shader_catalog.cpp. Keep GNM
slot numbers separate from final Metal indices and the raw guest shader ID
separate from the material permutation and Metal function suffix.
"""
import hashlib
import struct


def techniques(data, start, size):
    end = start+size

    def check(at, length):
        if at < start or at+length > end:
            raise ValueError("reference outside technique record")
        return at

    def num(at, fmt="I"):
        return struct.unpack_from("<"+fmt, data, check(at, struct.calcsize("<"+fmt)))[0]

    def relative(at):
        return check(at+num(at, "i"), 1)

    def stage_header(header, stage):
        fixed = 60 if stage == 0 else 40
        check(header, fixed)
        code = header+num(header+8)
        count = data[header+3]
        n = fixed+count*4
        if stage == 0:
            n += data[header+56]*2
        else:
            n += data[header+36]*4+data[header+37]*2
        check(header, n)
        if (n+3) & ~3 != code-header or num(header+12) != 0xffffffff or num(code) != 0xbeeb03ff:
            raise ValueError("invalid linked shader header")
        footer = check(code+8*(num(code+4)+1), 28)
        flags = num(footer+8)
        if (data[footer:footer+8] != b"OrbShdr\7" or (flags>>2)&15 != stage or
                not 8 <= flags>>8 <= footer-code):
            raise ValueError("stage disagrees with linked program")
        usage = [list(row) for row in struct.iter_unpack("4B", data[header+fixed:header+fixed+count*4])]
        return code, hashlib.sha256(data[header+16:code]).hexdigest(), usage, num(footer+16, "Q")

    count = num(start+8)
    check(start+12, count*4)
    budget = size//8
    for index in range(count):
        group = start+num(start+12+index*4)
        entries = num(group)
        at = check(group+num(group+8, "Q"), entries*8)
        budget -= entries
        if budget < 0:
            raise ValueError("oversized technique list")
        for i in range(entries):
            base = check(group+num(at+i*8, "Q"), 0x8c)
            entry = dict(key=f"{num(base+20):08x}", permutation=f"{num(base+32, 'Q'):016x}")
            for name, pointer, n in (("vertices", 0x64, 0x3a), ("textures", 0x78, 0x44)):
                length = num(base+n, "H")
                first = check(relative(base+pointer), length*4) if length else 0
                slots = []
                for j in range(length):
                    word = num(first+4*j)
                    slot, source = (word>>9)&511, (word>>20)&2047
                    slots.append([slot, source, word & 511] if name == "vertices" else [slot, source])
                entry[name] = slots
            stages = {}
            for offset, stage in ((0x84, 1), (0x88, 0)):
                if num(base+offset):
                    header = stage_header(relative(base+offset), stage)
                    stages[stage] = header
                    entry["vertex" if stage else "fragment"] = f"{header[3]:016x}"
            yield entry, stages
