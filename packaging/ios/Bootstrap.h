// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include "Dma.h"
#include "GnmStop.h"

typedef struct {
    uint64_t modules, entry, functions;
    int video_open, flip_rate, buffers, preview_complete;
    uint64_t draws, flips, indexedDepthReceipt;
    char missing[128];
    char error[256];
} G3BootReport;

typedef struct {
    uint32_t format, tiling, aspect, width, height, pitch, option, reserved;
    uint64_t reserved64;
} G3BufferAttribute;

// Values are part of the linked compute dispatch table read by shader_package.py.
enum { G3CSCopy=1, G3CSAmbient, G3CSVolume, G3CSPrebaked };

typedef struct G3Draw {
    uintptr_t address;
    uint64_t vs, ps, cs;
    uint32_t flat[78], depth_sync, strip;
    uint32_t compute_path, compute_groups[3];
    unsigned samples_passed, gpu_predicate;
    uint32_t width, height, color[4], format;
    uint32_t color_samples, depth_samples, stencil;
    float depth;
    uintptr_t stencil_address;
    uintptr_t input_z, input_stencil, output_z;
    uint32_t depth_params[36];
    // Valid for the synchronous draw callback. The submit worker owns the register snapshot.
    const uint32_t *context, *shader;
    // Look-ahead stays inside the current owned PM4 chunk and synchronous draw.
    const uint32_t *following;
    uint32_t remaining;
    uint32_t dirty;
    uintptr_t index_address;
    uint32_t index_size, index_count, instances;
    float vertices[20];
    uint32_t vertex_count, vertex_bytes, fragment_bytes, point_sample;
    uintptr_t second, color_source;
    uint32_t post_inputs, post_blend;
    uint32_t vertex_params[16], fragment_params[8];
    uint32_t tex_width, tex_height, tex_pitch;
    unsigned tex_format;
    const uint8_t *texture;
    // Optional previous draw, owned by this synchronous PM4 walk.
    const struct G3Draw *postPrefix;
} G3Draw;

typedef struct {
    uintptr_t address;
    uint64_t value;
    unsigned source,interrupt;
} G3Release;
int gow3_ios_release(G3Release event);
int gow3_ios_dma(G3Dma transfer);
int gow3_ios_publish(G3Release event,uint64_t *physical);
// G3_TRY_GPU_PREDICATE returns -1 on encoder error, 0 on a miss, 1 on a hit.
enum { G3_ZPASS_EVENT, G3_TEST_PREDICATE, G3_WAIT_WORD, G3_TRY_GPU_PREDICATE };
int gow3_ios_query(uintptr_t address,int operation);
void g3_submit_failed(void);

#if G3_PLAY_ASPECT
#include "PlayAspect.h"
#endif

typedef enum { G3_FLIP_FAILED, G3_FLIP_CLEAR, G3_FLIP_TEXTURE } G3FlipResult;
enum { G3_VIDEO_RESIZED=1, G3_VIDEO_RING_TEXTURE_FAILED=-1, G3_VIDEO_RING_ALLOCATOR_FAILED=-2 };

typedef struct { uint64_t vs,ps; } G3EmbeddedPair;

typedef struct {
    void *context;
    uint32_t width, height;
    int (*resize)(void *context, uint32_t width, uint32_t height);
    int (*targets)(void *context, unsigned first, unsigned count, const G3BufferAttribute *attr);
    int (*drawGuest)(void *context, unsigned target, const G3Draw *draw);
    G3FlipResult (*flip)(void *context, int index, uint64_t deadline);
    int preview;
    int (*flush)(void *context,int wait);
    int (*release)(void *context,G3Release event);
    int (*dma)(void *context,G3Dma transfer);
    int (*query)(void *context,uintptr_t address,int operation);
    // This sink copies to unpublished storage. Single-image sinks must
    // wait before their copy to preserve visibility across redraws.
    int delayedCopyPublication;
    const void *checkedPairs;  // Raw plist data has no alignment guarantee.
    unsigned checkedPairCount;
    unsigned sourceFPS;
} G3Display;

/* The native runtime owns a process-wide guest registry. Start once on a
 * worker thread, with the trusted loader inputs from the app bundle. */
int gow3_ios_boot(const char *bundle, const char *app0, const char *user, G3Display display, G3BootReport *result);
int gow3_ios_probe(int argc, char **argv);
uintptr_t gow3_ios_video_resolve(const char *name);
uintptr_t gow3_ios_event_resolve(const char *name);
int gow3_ios_video_active(void);
unsigned gow3_ios_video_rate(void);
int gow3_ios_set_source_fps(unsigned rate);
unsigned gow3_ios_hud_target(void);
int gow3_ios_checked_pair(uint64_t vs,uint64_t ps);
float gow3_ios_gamma(void);
int gow3_ios_draw(const G3Draw *draw);
unsigned gow3_ios_slot(uintptr_t address);
enum { G3_END_PASS, G3_READBACK, G3_SEAL, G3_QUERY, G3_PREDICATE, G3_WAIT_LABEL, G3_DMA_WAIT, G3_END_COMPUTE, G3_FRAME_START };
int gow3_ios_flush(int wait);
void gow3_ios_eop(void);
void gow3_ios_flip_event(int64_t arg);
uint32_t g3FlipProgress(void);
int g3WaitForFlipProgress(uint32_t observed);
void gow3_ios_checkpoint(void);
int gow3_ios_stopping(void);
void gow3_ios_cancel_event_waits(void (*checkpoint)(void));
void gow3_ios_post_stop(const char *reason);
void gow3_ios_post_packet_stop(const char *reason,uint64_t job,const G3GnmStop *packet);
extern uint64_t bb_image_base;
_Noreturn void gow3_ios_stop(const char *reason);
_Noreturn void gow3_ios_missing(const char *name);
_Noreturn void gow3_ios_end_worker(void);
void gow3_ios_modules_ready(uint64_t modules, uint64_t entry, uint64_t base);
