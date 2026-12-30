# SPDX-License-Identifier: GPL-2.0-or-later
"""Signed Play Pair trust anchors derived from the offline-audited volume."""
import hashlib
import struct
import pso_seed

SEED="graphics/pso_manifest.tsv"
PREBAKE="graphics/prebake.bin"
PREFIX="graphics/ShaderCatalog/"
HEADER=struct.Struct("<8s32sII")
INDEX_LIMIT=32 << 20


def span_digest(span,limit):
    if not 0<span.size<=limit: raise ValueError("Unexpected protected graphics entry length")
    h=hashlib.sha256()
    for piece in span.chunks(): h.update(piece)
    return h.digest()


def prebake_prefix(span):
    with span.path.open("rb") as f:
        f.seek(span.offset)
        header=f.read(HEADER.size)
        if len(header)!=HEADER.size: raise ValueError("Short prebake heading")
        magic,_,routes,objects=HEADER.unpack(header)
        n=HEADER.size+routes*16+objects*136
        if magic!=b"G3PREB01" or not 0<objects<=routes<=1<<20 or not n<=min(INDEX_LIMIT,span.size):
            raise ValueError("Unbounded prebake index")
        arrays=f.read(n-HEADER.size)
        if len(arrays)!=n-HEADER.size: raise ValueError("Short prebake index")
        return hashlib.sha256(header+arrays).digest()


def runtime_pins(entries):
    recipes={name[len(PREFIX):]:span_digest(span,16384) for name,span in entries.items()
             if name.startswith(PREFIX) and name.endswith(".recipe")}
    return {"version":1,"recipes":recipes,
            "seed":span_digest(entries[SEED],pso_seed.LIMIT) if SEED in entries else b"",
            "prebake_index":prebake_prefix(entries[PREBAKE]) if PREBAKE in entries else b""}
