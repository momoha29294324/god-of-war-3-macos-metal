// SPDX-License-Identifier: GPL-2.0-or-later
#include "Audio.h"
#include "Bootstrap.h"
#include <stdlib.h>
#include <stdint.h>
#include <time.h>
#if !G3_AIR_WIDE_FIRST_RECT
#error This metadata-only clock must not be linked in Play
#endif
struct G3Audio {
    int block, alignment, head, count;
    uint64_t deadline[8];
    int size[8];
};
static uint64_t now_ns(void) {
    return clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
}
static int trim(G3Audio *s,uint64_t now) {
    while (s->count && s->deadline[s->head]<=now) {s->head=(s->head+1)&7;--s->count;}
    int bytes=0;
    for(int i=0;i<s->count;i++)bytes+=s->size[(s->head+i)&7];
    return bytes;
}
static int enqueue(G3Audio *s,int bytes,uint64_t now) {
    trim(s,now);
    if (s->count==8) return 0;
    int last=(s->head+s->count-1)&7, next=(last+1)&7;
    const uint64_t start=s->count?s->deadline[last]:now;
    s->deadline[next]=start+(uint64_t)(bytes/s->alignment)*1000000000ull/48000u;
    s->size[next]=bytes;
    ++s->count;
    return 1;
}
G3Audio *g3_audio_open(int channels,int floating,int frames) {
    if(channels<1 || channels>2 || (floating!=0 && floating!=1) || frames!=256)
        gow3_ios_stop("Air no-device unqualified AudioOut port");
    G3Audio *s=calloc(1,sizeof(*s));
    if(!s)gow3_ios_stop("Air no-device clock allocation failed");
    s->alignment=channels*(floating?4:2);
    s->block=frames*s->alignment;
    return s;
}
void g3_audio_close(G3Audio *s) {free(s);}
int g3_audio_queued(G3Audio *s) {return s?trim(s,now_ns()):0;}
int g3_audio_write(G3Audio *s,const void *marker,int bytes) {
    if(!s || !marker || bytes<=0 || bytes>s->block || bytes%s->alignment)
        gow3_ios_stop("Air no-device unqualified AudioOut write");
    return enqueue(s,bytes,now_ns());
}
#ifdef G3_AIR_WIDE_CLOCK_FIXTURE
#include <assert.h>
#include <unistd.h>
_Noreturn void gow3_ios_stop(const char *reason) {(void)reason;_Exit(2);}
int main(void) {
    G3Audio *s=g3_audio_open(2,0,256);
    assert(enqueue(s,1024,10000) && enqueue(s,512,10000));
    assert(trim(s,10000)==1536 && trim(s,5343333)==512 && trim(s,8009999)==0);
    for (int i=0;i<8;i++) assert(enqueue(s,1024,20000000));
    assert(!enqueue(s,1024,20000000) && trim(s,100000000)==0);
    g3_audio_close(s);
    return 0;
}
#endif
