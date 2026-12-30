// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
typedef struct {
    unsigned kind,protect,owner_type,owners;
    uint64_t vm_bytes,owner_bytes; // available bytes from base, never absolute guest VA
} G3AirNativeDualVM;
enum { G3_AIR_DUAL_FORMAT=1, G3_AIR_DUAL_FLAGS=2, G3_AIR_DUAL_EXTENT=4,
       G3_AIR_DUAL_FOOTPRINT=8, G3_AIR_DUAL_DEST=16 };
static inline unsigned g3AirDualReject(unsigned format,uint32_t flags,
    unsigned w,unsigned h,unsigned sw,unsigned sh,uint64_t source_bytes,bool destination) {
    return (format!=0x24a ? G3_AIR_DUAL_FORMAT : 0) |
        (flags!=0xe4e10f2e ? G3_AIR_DUAL_FLAGS : 0) |
        (w!=sw || h!=sh ? G3_AIR_DUAL_EXTENT : 0) |
        (!source_bytes ? G3_AIR_DUAL_FOOTPRINT : 0) |
        (!destination ? G3_AIR_DUAL_DEST : 0);
}
#if G3_AIR_NATIVE_STOCK_FLOW
uint64_t g3AirNativeDualMappings(uintptr_t,uintptr_t,uintptr_t,G3AirNativeDualVM[3]);
#endif
