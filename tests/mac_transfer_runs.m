// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the actual Screen.m batching loop with controlled memory/replay hooks.
#import <Foundation/Foundation.h>
#include "TileLayout.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(v) do { if (!(v)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#v); return NO; } } while (0)

typedef struct { uintptr_t address; } TestDraw;
typedef struct {
    uintptr_t base;
    uint8_t *dst;
    size_t size,attempts,failAt,calls;
    uint32_t *events;
    size_t eventCount,eventCapacity;
    BOOL bad;
} TestMemory;
static TestMemory *current;
static const uint64_t physicalBase=0x123456788ULL;

static int runtime_memory_write_backing_runs(uintptr_t base,const uint32_t *runs,size_t count,
                                             const void *packed,size_t packedBytes,size_t *completed,uint64_t *physical) {
    TestMemory *m=current;
    if (!completed || !physical || base!=m->base || !count || count>256) { m->bad=YES; return 0; }
    m->calls++;
    *completed=0;
    size_t source=0;
    for (size_t i=0;i<count;i++) {
        uint32_t offset=runs[i*2],length=runs[i*2+1];
        if (!length || offset>m->size || length>m->size-offset ||
            source>packedBytes || length>packedBytes-source) { m->bad=YES; return 0; }
        if (m->attempts++==m->failAt) return 0;
        physical[i]=physicalBase+offset;
        memcpy(m->dst+offset,(const uint8_t *)packed+source,length);
        source+=length;
        *completed=i+1;
    }
    if (source!=packedBytes) { m->bad=YES; return 0; }
    return 1;
}

@interface TestReplay : NSObject
- (void)wroteRuns:(const uint32_t *)runs count:(size_t)count physical:(const uint64_t *)physical;
@end
@implementation TestReplay
- (void)wroteRuns:(const uint32_t *)runs count:(size_t)count physical:(const uint64_t *)physical {
    TestMemory *m=current;
    for (size_t i=0;i<count;i++) if (physical[i]!=physicalBase+runs[2*i]) m->bad=YES;
    if (m->eventCount+count>m->eventCapacity) {
        m->bad=YES; return;
    }
    memcpy(m->events+2*m->eventCount,runs,count*2*sizeof(*runs));
    m->eventCount+=count;
}
@end

static BOOL actualLoop(const unsigned *map,unsigned width,unsigned height,unsigned texel,
                       unsigned stride,const uint32_t *params,
                       const uint8_t *result,TestReplay *_replay,TestDraw *draw) {
    unsigned row=width*texel;
#include "RunBody.inc"
    return YES;
}

// Existing implementation: contiguous row-major runs, written and invalidated
// one at a time; failAt simulates the same first rejected run as the mock.
static BOOL referenceLoop(const unsigned *map,size_t n,unsigned texel,const uint8_t *result,TestMemory *m) {
    size_t event=0;
    for (size_t j=0;j<n;) {
        size_t first=j++;
        while (j<n && map[j]==map[j-1]+texel) j++;
        size_t length=(j-first)*texel;
        if (event++==m->failAt) return NO;
        if (map[first]>m->size || length>m->size-map[first] || m->eventCount>=m->eventCapacity) return NO;
        memcpy(m->dst+map[first],result+first*texel,length);
        m->events[m->eventCount*2]=map[first];
        m->events[m->eventCount*2+1]=(uint32_t)length;
        m->eventCount++;
    }
    return YES;
}

static BOOL caseRun(unsigned mode,unsigned bpp,size_t failAt) {
    unsigned stride=0,bytes=0;
    const unsigned width=119,height=30,texel=bpp/8;
    const size_t n=(size_t)width*height;
    CHECK(g3_tile_layout(mode,1920,30,1920,bpp,&stride,&bytes));
    unsigned *map=malloc(n*sizeof(*map));
    uint8_t *source=malloc(n*texel),*dest=malloc(bytes),*expected=malloc(bytes);
    uint32_t *events=malloc(n*2*sizeof(*events)),*refEvents=malloc(n*2*sizeof(*refEvents));
    CHECK(map && source && dest && expected && events && refEvents);
    CHECK(g3_tile_offsets(mode,1920,30,1920,bpp,425,0,width,height,map));
    for (size_t i=0;i<n*texel;i++) source[i]=(uint8_t)(i*47u+3u);
    for (size_t i=0;i<bytes;i++) dest[i]=expected[i]=(uint8_t)(i*31u+17u);
    TestMemory actual={.base=0x10000000,.dst=dest,.size=bytes,.failAt=failAt,.events=events,.eventCapacity=n};
    TestMemory reference={.base=0x10000000,.dst=expected,.size=bytes,.failAt=failAt,.events=refEvents,.eventCapacity=n};
    TestReplay *replay=[TestReplay new];
    TestDraw draw={.address=actual.base};
    current=&actual;
    BOOL got=actualLoop(map,width,height,texel,stride,NULL,source,replay,&draw);
    BOOL want=referenceLoop(map,n,texel,source,&reference);
    CHECK(!actual.bad && got==want && actual.eventCount==reference.eventCount);
    CHECK(memcmp(dest,expected,bytes)==0);
    CHECK(memcmp(events,refEvents,actual.eventCount*2*sizeof(*events))==0);
    if (failAt==SIZE_MAX) CHECK(actual.calls>1); // exercises the 256-run boundary
    free(map); free(source); free(dest); free(expected); free(events); free(refEvents);
    return YES;
}

static BOOL linearRun(unsigned texel,unsigned padding,size_t failAt) {
    enum { width=17,height=513 };
    const uint32_t params[]={padding,3};
    const unsigned row=width*texel,stride=(width+2*padding)*texel;
    size_t bytes=(height+5)*stride,completed=MIN(failAt,(size_t)height);
    uint8_t *source=malloc(row*height),*dest=malloc(bytes),*expected=malloc(bytes);
    CHECK(source && dest && expected);
    uint32_t events[height*2];
    memset(dest,0xa5,bytes);
    memset(expected,0xa5,bytes);
    for (size_t i=0;i<row*height;i++) source[i]=(uint8_t)(i*53+7);
    TestMemory m={.base=0x10000000,.dst=dest,.size=bytes,.failAt=failAt,
                  .events=events,.eventCapacity=height};
    TestDraw draw={.address=m.base};
    current=&m;
    BOOL ok=actualLoop(NULL,width,height,texel,stride,params,source,[TestReplay new],&draw);
    CHECK(!m.bad && ok==(completed==height) && m.eventCount==completed);
    CHECK(m.calls==(failAt<height ? failAt/256+1 : (height+255)/256));
    for (size_t j=0;j<completed;j++) {
        size_t offset=(3+j)*stride+padding*texel;
        CHECK(events[2*j]==offset && events[2*j+1]==row);
        memcpy(expected+offset,source+j*row,row);
    }
    CHECK(!memcmp(dest,expected,bytes));
    free(source); free(dest); free(expected);
    return YES;
}

#include "TransferMap.inc"

static BOOL transferMaps(void) {
    G3TransferMap cache={0};
    NSData *first=g3TransferOffsets(&cache,14,1664,720,1664,32,0,0,1564,720);
    CHECK(first && first==g3TransferOffsets(&cache,14,1664,720,1664,32,0,0,1564,720));
    NSData *clipped=g3TransferOffsets(&cache,14,1664,720,1664,32,1,0,1564,720);
    CHECK(clipped && clipped!=first && ![first isEqualToData:clipped]);
    CHECK(!g3TransferOffsets(&cache,14,1664,720,1664,32,101,0,1564,720));
    CHECK(!cache.offsets);
    NSData *source=g3TransferOffsets(&cache,10,1664,720,1664,32,0,0,1564,720);
    CHECK(source && ![source isEqualToData:first]);
    NSData *target=g3TransferOffsets(&cache,14,1664,720,1664,32,0,0,1564,720);
    CHECK([target isEqualToData:first]);
    CHECK(g3TransferOffsets(&cache,14,2048,720,2048,32,0,0,2048,720) && !cache.offsets);
    return YES;
}

int main(void) { @autoreleasepool {
    if (!transferMaps()) return 1;
    const unsigned modes[]={10,14},bits[]={8,16,32,64,128};
    const size_t failures[]={SIZE_MAX,0,1,254,255,256,257,512};
    for (unsigned b=0;b<5;b++) for (unsigned f=0;f<sizeof(failures)/sizeof(failures[0]);f++)
        if (!linearRun(bits[b]/8,0,failures[f]) || !linearRun(bits[b]/8,7,failures[f])) return 1;
    for (unsigned m=0;m<2;m++) for (unsigned b=0;b<5;b++)
        for (unsigned f=0;f<sizeof(failures)/sizeof(failures[0]);f++)
            if (!caseRun(modes[m],bits[b],failures[f])) return 1;
    puts("Screen transfer batches match original bytes, ranges and failure prefix");
    return 0;
} }
