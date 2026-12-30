"""Offline recovery gate; does not touch assets, render, or enable profiles."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Range:
    base:int
    end:int
    physical:int
    block_base:int
    block_end:int
    gpu_access:int

SPAN=1664*768*4

def registered_slots(width,height,pitch,slots):
    """Three exact display ranges; dimensions alone identify no live resource."""
    if (width,height,pitch)!=(1560,720,1664) or len(slots)!=3:
        return False
    for i,r in enumerate(slots):
        if not (0<r.base<=r.end-SPAN and 0<=r.block_base<=r.physical<=r.block_end-SPAN):
            return False
        if max(r.end,r.block_end)>=1<<64 or r.gpu_access!=3:
            return False
        for s in slots[:i]:
            if abs(r.base-s.base)<SPAN or abs(r.physical-s.physical)<SPAN:
                return False
    return True

def first_rectangle(slots,*,address,physical,width,height,pitch,rows,tile,vs,ps,
                    primitive,vertices,indexed,instances,samples,color_mask,db_control,
                    db_clear,db_bound,generation_before,generation_after,
                    fragment_sha256):
    """One offline equal-to-receipt check; never authorizes a GPU dispatch."""
    return (registered_slots(width,height,pitch,slots)
        and (address,physical)==(slots[0].base,slots[0].physical)
        and (rows,tile,primitive,vertices,indexed,instances,samples,color_mask,db_control,db_clear,db_bound)
         ==(768,10,17,3,False,1,1,15,0x772,3,False)
        and (vs,ps)==(0x2bde139b2d7fe5be,0x2bde139bde4ef56e)
        and generation_before>0 and not generation_before%2 and generation_before==generation_after
        and fragment_sha256=="374708fff7719dd5979ec875d56cd2286f6d3cf7ec317a3b25632aab28ec37bb")
