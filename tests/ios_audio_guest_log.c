// SPDX-License-Identifier: GPL-2.0-or-later
// Compile the iOS runtime branch on a Mac with a zero-buffer fake audio port.
#include <TargetConditionals.h>
#undef TARGET_OS_IOS
#define TARGET_OS_IOS 1
#define GOW3_IOS 1
#include "../src/runtime_audio.c"
#include <assert.h>

struct G3Audio { int unused; };
static G3Audio fake;
G3Audio *g3_audio_open(int channels,int floating,int frames) {
    assert(channels==2 && !floating && frames==256);
    return &fake;
}
void g3_audio_close(G3Audio *audio) { assert(audio==&fake); }
int g3_audio_queued(G3Audio *audio) { assert(audio==&fake); return 2048; }
int g3_audio_write(G3Audio *audio,const void *data,int bytes) {
    assert(audio==&fake && data && bytes==1024);
    return 1;
}
bool g3_audio_gap_enabled(void) { return false; }
void g3_audio_gap_record(G3GapEvent event) { (void)event; assert(0 && "gap tracing disabled"); }
uint64_t g3_audio_diag_epoch(void) {return 1;}
void g3_audio_diag_port(G3Audio *a,int port) {assert(a==&fake && port==0);}
uintptr_t runtime_lookup(const RuntimeExport *table,size_t count,const char *name) {
    (void)table; (void)count; (void)name;
    return 0;
}

int main(int argc,char **argv) {
    assert(argc==3 && g3_mobile_log_start(argv[1]) && g3_mobile_log_capture_stdio());
    if (!strcmp(argv[2],"unset")) assert(!unsetenv("GOW3_AUDIO_STATS"));
    else assert(!setenv("GOW3_AUDIO_STATS",argv[2],1));
    assert(!unsetenv("GOW3_AUDIO_DUMP"));
    assert(audio_init()==0);
    int handle=audio_open(1,0,0,256,48000,1), error=0;
    Port *p=port_of(handle,&error);
    assert(p && p->stream==&fake);
    assert(p->stats==!strcmp(argv[2],"1"));
    int16_t silent[512]={0};
    assert(output_port(handle,silent,0,entry_stamp(),0)==512);
    // Force the real window due without a five-second sleep.
    p->stat_start_ns=now_ns()-6000000000u;
    assert(output_port(handle,silent,0,entry_stamp(),0)==512);
    assert(output_port(handle,silent,0,entry_stamp(),0)==512);
    // Even a forged exact textual match is not a trusted host record.
    puts("audio-guest-stats port=15 buffers=777 expected=937 maxGapMs=0.00 minQueuedBytes=0 starved=9");
    puts("Audio stats port 16: 778 buffers/5s (expected 937), max gap 0.00 ms, min queued 0 bytes, starved 9");
    puts("audio-guest-stats port=17 buffers=779 expected=937 maxGapMs=0.00 minQueuedBytes=0 starved=9 /private/secret");
    puts("other user text audio-guest-stats port=18 buffers=780");
    assert(audio_close(handle)==0);
    g3_mobile_log_flush();
    return 0;
}
