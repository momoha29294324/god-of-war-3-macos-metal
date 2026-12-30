// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef enum {
    G3_GNM_NO_STOP=0,
    G3_GNM_WALK,
    G3_GNM_PACKET,
    G3_GNM_QUERY_FINALIZE,
    G3_GNM_SUBMIT,
    G3_GNM_WRITEBACK,
} G3GnmStopSite;

enum { G3_GNM_MAX_IB_DEPTH=4 };

typedef struct {
    G3GnmStopSite site;
    uint32_t packetWord; // Dword offset in the active DCB or current IB, never its address.
    unsigned depth;
    int opcode; // -1 unless a complete type-3 packet has been checked.
    bool hasPacket;
} G3GnmStop;

static inline void g3_gnm_packet_stop(G3GnmStop *stop,G3GnmStopSite site,
                                     unsigned depth,uint32_t packetWord,int opcode) {
    if (!stop) return;
    stop->site=site;
    stop->packetWord=packetWord;
    stop->depth=depth;
    stop->opcode=opcode;
    stop->hasPacket=true;
}

#ifdef __cplusplus
extern "C" {
#endif
typedef const char *(*G3GnmExecute)(void *,const uint32_t *,uint32_t);
const char *g3_walk(void *,const uint32_t *,uint32_t,G3GnmExecute,G3GnmStop *);
#ifdef __cplusplus
}
#endif
