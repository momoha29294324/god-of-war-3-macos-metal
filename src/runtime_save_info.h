// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include <stddef.h>
#ifdef __APPLE__
#include <TargetConditionals.h>
#endif

typedef struct {
    char title[128], subtitle[128], detail[1024];
    uint32_t user_param; int32_t pad;
    int64_t mtime;
    uint8_t reserved[32];
} RuntimeSaveParam;

/* OrbisSaveDataParam (1328 bytes) of a save directory of the current title. */
#define RUNTIME_SAVE_PARAM_SIZE 1328
int runtime_savedata_param(int32_t user, const char *dir, void *param);
int runtime_savedata_icon(int32_t user, const char *dir, char *out, size_t size);

#if defined(GOW3_IOS_PLAY) && defined(__APPLE__) && TARGET_OS_IOS
// Slot order is the guest's. The optional new item precedes dirs[0].
int g3_save_choice_begin(uint32_t type, int32_t user, const char dirs[][32], int count, int has_new);
void g3_show_save_dialog(uint32_t type, int32_t user, const char dirs[][32], int count, int has_new);
#endif
