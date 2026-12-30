// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/DisplayFPS.h"
#include "../packaging/ios/GameFPS.h"
#include <assert.h>
static void checkPerformance(void) {
    G3DisplayFPS display={0};
    g3DisplayFPSReset(&display,true);
    for (unsigned i=0;i<60;++i) {
        G3DisplayTicket ticket=g3DisplayFPSIssue(&display);
        assert(g3DisplayFPSRecordDrawable(&display,ticket,10+i/60.,1,i%2));
    }
    double base;
    assert(fabs(g3DisplayFPSRate(&display,11,&base)-60)<1e-6 && fabs(base-30)<1e-6);
    assert(g3DisplayFPSRate(&display,12,&base)<0 && base<0);

    G3HUDHistoryWindow h={0};
    g3HUDOriginal(&h,NAN,30);
    g3HUDOriginal(&h,1,30);
    assert(g3HUDSlowPercent(&h,1,60)<0);
    g3HUDOriginal(&h,1.05,30); // exactly 1.5 periods
    g3HUDOriginal(&h,1.12,30);
    assert(g3HUDSlowPercent(&h,1.13,60)==50);
    g3HUDOriginal(&h,1.09,30); // late confirmation splits the slow interval
    assert(g3HUDSlowPercent(&h,1.13,60)==0);
    assert(g3HUDSlowPercent(&h,31.13,60)<0);
    g3HUDOriginal(&h,32,40);
    assert(g3HUDSlowPercent(&h,32,60)<0); // target switch clears old samples
    g3HUDOriginal(&h,32.04,40);
    assert(g3HUDSlowPercent(&h,32.05,60)==0 && g3HUDSlowPercent(&h,32.05,120)==100);
    for (unsigned i=0;i<5000;++i) g3HUDOriginal(&h,40+i/120.,120);
    assert(h.count==G3HUDHistory && g3HUDSlowPercent(&h,82,120)==0);

    G3HUDGPUCounters previous={0},next={.time=10};
    assert(g3HUDGPURead(&previous,next).load<0);
    next=(G3HUDGPUCounters){.time=11,.draws=30,.replayNS=450000000,.flows=20,.flowNS=70000000};
    G3HUDGPU gpu=g3HUDGPURead(&previous,next);
    assert(gpu.load==52 && gpu.drawMS==15 && gpu.flowMS==3.5);
    next.time++;
    gpu=g3HUDGPURead(&previous,next);
    assert(gpu.load<0 && gpu.drawMS<0 && gpu.flowMS<0);
    next.time++; next.draws+=60; next.replayNS+=1200000000;
    gpu=g3HUDGPURead(&previous,next);
    assert(gpu.load==100 && gpu.drawMS==20);
    next.time++; next.draws++; next.replayNS+=1000000; next.invalid++;
    gpu=g3HUDGPURead(&previous,next);
    assert(gpu.load<0 && gpu.drawMS<0);
    next.time+=2; next.draws++; next.replayNS+=1000000;
    assert(g3HUDGPURead(&previous,next).load<0);
}
int main(void) {
    checkPerformance();
    G3DisplayFPS s={0};
    G3FPSSample render={100,10.0};
    assert(g3DisplayFPSIssue(&s).number==0 && g3DisplayFPSRate(&s,11.0,NULL)<0);
    assert(g3GameFPS(&render,160,11.0)==60.0); // default render-only metric unchanged
    g3DisplayFPSReset(&s,true);
    for(int i=0;i<30;++i) {
        double time=11.005+i/30.0;
        const G3DisplayTicket a=g3DisplayFPSIssue(&s);
        assert(!g3DisplayFPSRecord(&s,a,0) && !g3DisplayFPSRecord(&s,a,NAN));
        assert(g3DisplayFPSRecord(&s,a,time));
        assert(!g3DisplayFPSRecord(&s,a,time)); // repeat of same ticket
        assert(!g3DisplayFPSRecord(&s,g3DisplayFPSIssue(&s),time)); // same visible instant
        (void)g3DisplayFPSIssue(&s); // skipped/no callback
    }
    assert(fabs(g3DisplayFPSRate(&s,12.0,NULL)-30)<1.e-8);
    assert(g3GameFPS(&render,220,12.0)==60.0);
    assert(g3VideoOutSize(960,540)==((uint64_t)960<<32|540)); // output/drawable size independent
    assert(g3DisplayFPSRate(&s,12.4,NULL)<0); // stale no fake 30
    G3DisplayTicket background=g3DisplayFPSIssue(&s);
    g3DisplayFPSReset(&s,false);
    assert(!g3DisplayFPSRecord(&s,background,12.5));
    g3DisplayFPSReset(&s,true);
    assert(!g3DisplayFPSRecord(&s,background,13.0));
    G3DisplayTicket a=g3DisplayFPSIssue(&s),b=g3DisplayFPSIssue(&s);
    uint64_t out=g3VideoOutSize(1920,1080), oldOut=g3VideoOutSize(2560,1440);
    assert(g3DisplayFPSRecordDrawable(&s,b,13.5,out,false));
    assert(g3DisplayFPSRecordDrawable(&s,a,13.0,oldOut,false)); // old callback doesn't replace newer drawable
    assert(s.drawableSize==out && s.drawableShown==13.5);
    assert(!g3DisplayFPSRecordDrawable(&s,b,13.5,oldOut,false) && s.drawableSize==out);
    const double slower=g3DisplayFPSRate(&s,13.51,NULL);
    assert(fabs(slower-2.)<1.e-8); // real presents, not the requested cap
    G3DisplayTicket old=g3DisplayFPSIssue(&s);
    g3DisplayFPSReset(&s,true); // rotation/layer resize
    assert(!g3DisplayFPSRecordDrawable(&s,old,14.0,oldOut,false));
    assert(!s.drawableSize && !s.drawableShown);
    const G3DisplayTicket final=g3DisplayFPSIssue(&s);
    assert(g3DisplayFPSRecord(&s,final,14.1) && g3DisplayFPSRate(&s,14.1,NULL)<0);
    for(unsigned i=0;i<=G3DisplayHistory;i++) (void)g3DisplayFPSIssue(&s);
    assert(!g3DisplayFPSRecord(&s,final,14.2)); // out-of-window duplicate cannot restore obsolete data
}
