// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
void g3_pending_label(uintptr_t address, uint64_t value, unsigned source, int add);
int g3_queue_wait_ready(const uint32_t *payload, uint32_t words);
#ifdef __cplusplus
}
#endif
