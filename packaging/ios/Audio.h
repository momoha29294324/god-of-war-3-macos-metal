// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <TargetConditionals.h>
#if TARGET_OS_IOS
// Main queue only. Output writers observe a new epoch after any transition.
void g3_audio_set_output_ready(bool ready);
void g3_audio_wake_recovery(void);
#endif
typedef struct G3Audio G3Audio;
G3Audio *g3_audio_open(int channels, int floating, int frames);
void g3_audio_close(G3Audio *audio);
int g3_audio_queued(G3Audio *audio);
int g3_audio_write(G3Audio *audio, const void *samples, int bytes);

#if TARGET_OS_IOS
uint64_t g3_audio_diag_epoch(void);
void g3_audio_diag_port(G3Audio *,int);
#endif
