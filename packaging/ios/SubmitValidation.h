// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>

// PS4 Native sceGnmSubmitCommandBuffers validation. The caller additionally
// checks word alignment, guest mappings and the size of the owned snapshot.
#define ORBIS_GNM_ERROR_INVALID_VALUE ((int32_t)0x80d11000)
static inline int32_t g3ValidateSubmit(uint32_t count,const uint32_t **dcb_gpu_addrs,
                                     const uint32_t *dcb_sizes_in_bytes,const uint32_t **ccb_gpu_addrs,
                                     const uint32_t *ccb_sizes_in_bytes) {
#include "third_party/ps4-native-mac/validate_submit.inc"
    return 0;
}
#undef ORBIS_GNM_ERROR_INVALID_VALUE
