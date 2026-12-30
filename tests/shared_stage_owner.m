// SPDX-License-Identifier: GPL-2.0-or-later
// Test actual draw table shadow with spy Objective-C selectors, no GPU.
#import <Foundation/Foundation.h>
#import "DrawState.h"
#import "PassPlanner.h"
#import "PostArguments.h"
#import "BindingPlan.h"
#include <assert.h>
static uint64_t gen=2;
uint64_t runtime_memory_metal_generation(void) { return gen; }
@interface Spy:NSObject
@property NSUInteger writes,width,height;
@property float units,slope,clamp;
@end
@implementation Spy
- (void)setAddress:(MTLGPUAddress)address atIndex:(NSUInteger)index { (void)address; (void)index; _writes++; }
- (void)setTexture:(MTLResourceID)value atIndex:(NSUInteger)index { (void)value; (void)index; _writes++; }
- (void)setSamplerState:(MTLResourceID)value atIndex:(NSUInteger)index { [self setTexture:value atIndex:index]; }
- (void)setDepthBias:(float)units slopeScale:(float)slope clamp:(float)clamp {
    _units=units; _slope=slope; _clamp=clamp; _writes++;
}
@end

static void testStencil(void) {
    uint32_t c[1024]={0},refs[2];
    c[0x200]=0x700737; // Always, LessEqual, front applies to both faces.
    c[0x10b]=0x30030;
    c[0x10d]=0x01ffff00;
    for (unsigned i=0;i<256;i++) {
        c[0x10c]=0x01ffff00|i;
        assert(g3StencilReferences(c,refs) && refs[0]==i && refs[1]==i);
    }
    c[0x200]|=128;
    c[0x10b]=0x20040;
    assert(g3StencilReferences(c,refs) && refs[0]==1 && refs[1]==255);
    c[0x200]=0x4004b9; // Gaia receiver, read only.
    c[0x10b]=0;
    c[0x10c]=c[0x10d]=0x01005f5f;
    assert(g3StencilReferences(c,refs) && refs[0]==95 && refs[1]==95);
    c[0x200]=0x201; // Equal, depth disabled. Z-fail is unreachable.
    c[0x10b]=0x240;
    c[0x10c]=0xaaf00f05;
    assert(g3StencilReferences(c,refs) && refs[0]==0xa5);
    c[0x10c]=0xaaffff05;
    assert(!g3StencilReferences(c,refs)); // Compare and write disagree.
    c[0x200]=0x733;
    assert(!g3StencilReferences(c,refs)); // Z-pass and Z-fail disagree.
    c[0x200]=0;
    assert(g3StencilReferences(c,refs));
}

static void testDepthBias(void) {
    Spy *en=[Spy new];
    uint32_t c[1024]={0};
    float offset[]={0.25f,256.f,20000.f,32.f,30.f};
    memcpy(c+0x2df,offset,sizeof(offset));
    c[0x205]=0x1a42;
    g3PrepareDraw(YES,nil,nil);
    g3ApplyDepthBias((id)en,c);
    g3ApplyDepthBias((id)en,c);
    assert(en.writes==1 && en.units==20000 && en.slope==16 && en.clamp==0.25f);
    c[0x205]=0x1000;
    g3ApplyDepthBias((id)en,c);
    assert(en.writes==2 && en.units==30 && en.slope==2);
    c[0x205]=0x246;
    g3ApplyDepthBias((id)en,c);
    assert(en.writes==3 && !en.units && !en.slope && !en.clamp);
    g3PrepareDraw(YES,nil,nil);
    g3ApplyDepthBias((id)en,c);
    assert(en.writes==4);
}

int main(void) { @autoreleasepool {
    testStencil();
    testDepthBias();
    Spy *v=[Spy new],*f=[Spy new],*a=[Spy new],*b=[Spy new];
    id<MTL4ArgumentTable> vt=(id)v,ft=(id)f;
    MTLResourceID rid={42};
    g3PrepareDraw(YES,vt,ft);
    assert(g3TableImage(vt,1,rid,NO,a) && !g3TableImage(vt,1,rid,NO,a));
    g_enc_pso=(id)a;
    g3PrepareDraw(NO,vt,ft);
    assert(!g3TableImage(vt,1,rid,NO,a) && v.writes==1);
    assert(g3TableImage(vt,1,rid,NO,b) && v.writes==1);
    assert(g3TableImage(ft,1,rid,NO,a) && f.writes==1);
    assert(g3TableImage(vt,1,rid,YES,a) && v.writes==2);
    gen+=2; g3PrepareDraw(NO,vt,ft);
    assert(g3TableImage(vt,1,rid,NO,b) && v.writes==3);
    g3PrepareDraw(YES,vt,ft);
    assert(g3TableImage(vt,1,rid,NO,b) && v.writes==4);
    enc_r_args(nil,MTLRenderStageVertex,0x3000,2);
    enc_r_args(nil,MTLRenderStageFragment,0x4000,2);
    g_enc_pso=(id)b;
    g3PrepareDraw(NO,vt,ft);
    enc_r_args(nil,MTLRenderStageVertex,0x3000,2);
    enc_r_args(nil,MTLRenderStageFragment,0x4000,2);
    assert(v.writes==5 && f.writes==2);
    enc_r_args(nil,MTLRenderStageFragment,0x5000,2);
    assert(f.writes==3);
    g3PrepareDraw(NO,(id)a,ft);
    enc_r_args(nil,MTLRenderStageVertex,0x3000,2);
    assert(a.writes==1);
    G3PostData data={0};
    assert(g3GuestScene(&data.aux,960,540));
    assert(data.aux.sceneSize==0x021c03c0 && data.aux.logicalSceneSize==0x021c03c0);
    assert(g3GuestScene(&data.aux,1280,720));
    assert(!g3GuestScene(&data.aux,0,720) && !g3GuestScene(&data.aux,960,65536));
    assert(data.aux.sceneSize==0x02d00500 && data.aux.logicalSceneSize==0x02d00500);
    assert(g3GuestDimensions(&data.aux,960,540,1280,720));
    assert(data.aux.sceneSize==0x021c03c0 && data.aux.logicalSceneSize==0x02d00500);
    assert(!g3GuestDimensions(&data.aux,960,540,0,720));
    assert(!g3GuestDimensions(&data.aux,960,540,1280,65536));
    // Integer reads at the right and bottom edges must stay in the
    // resolved plane, including after a resize to an odd scene size.
    assert(!g3PostDepthCoordinates(&data.aux,false,961,540));
    assert(!g3PostDepthCoordinates(&data.aux,false,960,539));
    assert(g3PostDepthCoordinates(&data.aux,false,960,540));
    assert(data.aux.logicalSceneSize==data.aux.sceneSize);
    assert(g3GuestDimensions(&data.aux,1173,541,1564,720));
    assert(g3PostDepthCoordinates(&data.aux,false,1173,541));
    assert(data.aux.logicalSceneSize==(1173u|(541u<<16)));
    assert(g3GuestDimensions(&data.aux,586,270,782,360));
    assert(g3PostDepthCoordinates(&data.aux,true,1172,540));
    assert(data.aux.logicalSceneSize==(782u|(360u<<16)));
    G3GcnAux gcn={0};
    assert(g3GcnBufferSize(&gcn,55,1024));
    assert(!g3GcnBufferSize(&gcn,56,512) && !g3GcnBufferSize(&gcn,55,UINT32_MAX+1ull));
    assert(gcn.buf_sizes[55]==1024);
    a.width=128; a.height=64;
    assert(g3CanFoldDepth((id)a,(id)a,YES,NO,32,48));
    assert(!g3CanFoldDepth((id)a,(id)a,NO,NO,32,48));
    assert(!g3CanFoldDepth((id)a,(id)b,YES,NO,32,48));
    assert(!g3CanFoldDepth((id)a,(id)a,YES,YES,32,48));
    assert(!g3CanFoldDepth((id)a,(id)a,YES,NO,32,80));
} return 0; }
