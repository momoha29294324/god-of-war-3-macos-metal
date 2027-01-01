// SPDX-License-Identifier: GPL-2.0-or-later
// Guest vector memory with x86 ordering, without a full barrier per access.
//
// rc_vld and rc_vst put a DMB next to every vector access. Two 64-bit
// load-acquire (RCpc) or store-release instructions give each half the same
// ordering that rc.h already gives to scalars, for a fraction of the cost.
// Halves can be seen separately by another thread; nothing in the guest may
// rely on more than 64-bit atomicity without a locked instruction. Accesses that are not
// aligned to their element keep the original barrier.
static inline BbVec g3Vld(uint64_t address,int size) {
#if defined(__aarch64__)
    BbVec v;
    memset(&v,0,sizeof v);
    if (size>=8 && !(address&7)) {
        const uint64_t *p=(const uint64_t *)address;
        for (int i=0;i<size/8;++i) v.q[i]=__atomic_load_n(p+i,__ATOMIC_ACQUIRE);
        return v;
    }
    if (size==4 && !(address&3)) {
        uint32_t x=__atomic_load_n((const uint32_t *)address,__ATOMIC_ACQUIRE);
        memcpy(v.b,&x,4);
        return v;
    }
#endif
    return rc_vld(address,size);
}
static inline void g3Vst(uint64_t address,int size,BbVec v) {
#if defined(__aarch64__)
    if (size>=8 && !(address&7)) {
        uint64_t *p=(uint64_t *)address;
        for (int i=0;i<size/8;++i) __atomic_store_n(p+i,v.q[i],__ATOMIC_RELEASE);
        return;
    }
    if (size==4 && !(address&3)) {
        uint32_t x;
        memcpy(&x,v.b,4);
        __atomic_store_n((uint32_t *)address,x,__ATOMIC_RELEASE);
        return;
    }
#endif
    rc_vst(address,size,v);
}
// The executable's read-only segment never changes: no order to keep.
static inline BbVec g3VldConstant(uint64_t address,int size) {
    BbVec v;
    memset(&v,0,sizeof v);
    memcpy(v.b,(const void *)address,(size_t)size);
    return v;
}
