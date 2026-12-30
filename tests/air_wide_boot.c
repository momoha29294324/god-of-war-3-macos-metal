// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/Bootstrap.h"
#include "../packaging/ios/Audio.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#ifndef G3_AIR_WIDE_HEIGHT
#define G3_AIR_WIDE_HEIGHT 720
#endif
#if !G3_AIR_WIDE_REGISTRATION || !((G3_AIR_WIDE_HEIGHT==720 && (G3_AIR_WIDE_WIDTH==1440 || G3_AIR_WIDE_WIDTH==1560 || G3_AIR_WIDE_WIDTH==1680)) ||                                    (G3_AIR_WIDE_HEIGHT==960 && G3_AIR_WIDE_WIDTH==1280))
#error Only the audited registration proof may link this entry
#endif
#if !G3_AIR_WIDE_FIRST_RECT
static int resize(void *context,unsigned w,unsigned h) {
    (void)context;
    return w==G3_AIR_WIDE_WIDTH && h==G3_AIR_WIDE_HEIGHT;
}
static int targets(void *context,unsigned a,unsigned b,const G3BufferAttribute *c) {
    (void)context;(void)a;(void)b;(void)c;
    gow3_ios_stop("unexpected Air wide texture allocation");
}
#endif
void g3_show_dialog(const char *a,const char *b,const char *const *c,unsigned n,int i) {
    (void)a;(void)b;(void)c;(void)n;(void)i;gow3_ios_stop("Air wide UI request rejected");
}
#if !G3_AIR_WIDE_FIRST_RECT
G3Audio *g3_audio_open(int a,int b,int c) {
    (void)a;(void)b;(void)c;gow3_ios_stop("Air wide audio open rejected");
}
void g3_audio_close(G3Audio *s) {(void)s;}
void g3_audio_set_output_ready(bool ready) {(void)ready;}
void g3_audio_wake_recovery(void) {}
int g3_audio_write(G3Audio *s,const void *p,int n) {
    (void)s;(void)p;(void)n;gow3_ios_stop("Air wide audio write rejected");
}
int g3_audio_queued(G3Audio *s) {(void)s;return 0;}
#endif
#if !G3_AIR_WIDE_FIRST_RECT
_Thread_local bool g3PS4ComputeEncoderOpen;
#endif
#if !G3_AIR_WIDE_VIRTUAL_PAD
void g3_pad_restore(void) {}
uintptr_t runtime_pad_resolve(const char *n) {(void)n;return 0;}
void runtime_pad_report(void) {}
int runtime_pad_describe(void) {return 0;}
#endif
uintptr_t runtime_videodec_resolve(const char *n) {(void)n;return 0;}
uintptr_t runtime_ajm_resolve(const char *n) {(void)n;return 0;}
#if !G3_AIR_WIDE_FIRST_RECT
int main(int argc,char **argv) {
    const char *flag=getenv("G3_AIR_WIDE_REGISTRATION");
    if(argc!=4 || !flag || strcmp(flag,"exclusive-registration-only")) return 2;
    G3Display d={.width=G3_AIR_WIDE_WIDTH,.height=G3_AIR_WIDE_HEIGHT,.resize=resize,.targets=targets};
    G3BootReport r={0};
    const int ok=gow3_ios_boot(argv[1],argv[2],argv[3],d,&r);
    fprintf(stderr,"air-wide-final draws=%llu flips=%llu targets=%d result=%s\n",
            (unsigned long long)r.draws,(unsigned long long)r.flips,r.buffers,r.error);
    fflush(NULL);
    _Exit(ok<0 && !r.draws && !r.flips && !r.buffers &&
        !strcmp(r.error,"Air wide registration accepted; no dispatch") ? 0:5);
}
#endif
