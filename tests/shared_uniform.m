// SPDX-License-Identifier: GPL-2.0-or-later
// CPU-only production uniform: exercise alias-map version, byte validation and
// upload epochs across pass boundaries. NSData stands in for the live Metal arena.
#import <Foundation/Foundation.h>
#import "UniformSnapshot.h"
#import "PerfPhases.h"
#include <assert.h>

static uint8_t bytes[G3UniformMax];
static uint64_t gen=2;
static BOOL movedDuringCopy;
uint64_t runtime_memory_metal_generation(void) { return gen; }
static BOOL g3Read(uintptr_t address, void *out,size_t length) {
    if (address!=0x1000 || !length || length>sizeof(bytes)) return NO;
    memcpy(out,bytes,length);
    if (movedDuringCopy) gen+=2;
    return YES;
}
int runtime_memory_metal_matches(uintptr_t address,const void *out,uint64_t size) {
    return address==0x1000 && size<=sizeof(bytes) && !memcmp(bytes,out,size);
}
@interface Fixture : NSObject {
    G3Uniforms _uniform;
    NSMutableArray *_arena;
}
- (void)run;
@end
@implementation Fixture
- (G3Range)allocate:(NSUInteger)length {
    // Poison both the payload and the alignment padding so the production
    // upload path must initialize every byte the shader can inspect.
    NSUInteger aligned=(length+255)&~255ul;
    NSMutableData *v=[NSMutableData dataWithLength:aligned];
    memset(v.mutableBytes,0xa5,aligned);
    [_arena addObject:v];
    return (G3Range){(uintptr_t)v.mutableBytes,v.mutableBytes,aligned};
}
#define _replay self
#include "UniformMethod.inc"
#undef _replay
- (void)run {
    _arena=[NSMutableArray array];
    assert(!g3UniformBegin(&_uniform,0));
    assert(g3UniformBegin(&_uniform,1));
    G3Range unbound=[self payload:0 minimum:45];
    assert(unbound.contents && unbound.length==256);
    for (NSUInteger i=0;i<256;i++) assert(!((uint8_t *)unbound.contents)[i]);
    G3Range shortView=[self snapshot:0x1000 bytes:13 minimum:65];
    assert(shortView.contents && shortView.length==256);
    for (NSUInteger i=0;i<256;i++) assert(!((uint8_t *)shortView.contents)[i]);
    assert(![self snapshot:0x2000 bytes:1 minimum:32].contents);
    bytes[63]=7;
    G3Range a=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    assert(a.contents && ((uint8_t*)a.contents)[63]==7 && ((uint8_t*)a.contents)[G3UniformMax-1]==0);
    assert([self uniform:0x1000 bytes:64 need:G3UniformMax].contents==a.contents);
    bytes[63]=9;
    G3Range b=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    assert(b.contents!=a.contents && ((uint8_t*)a.contents)[63]==7);
    gen+=2;
    G3Range c=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    assert(c.contents!=b.contents);
    assert(g3UniformBegin(&_uniform,1));
    assert([self uniform:0x1000 bytes:64 need:G3UniformMax].contents==c.contents);
    assert(g3UniformBegin(&_uniform,2));
    G3Range d=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    assert(d.contents!=c.contents);
    bytes[0]=1; movedDuringCopy=YES;
    G3Range e=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    movedDuringCopy=NO;
    G3Range f=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    assert(f.contents!=e.contents && [self uniform:0x1000 bytes:64 need:G3UniformMax].contents==f.contents);
    ++gen; // active map writer: no cache hits/publication on an odd generation
    G3Range unstable=[self uniform:0x1000 bytes:64 need:G3UniformMax];
    assert(unstable.contents!=f.contents && [self uniform:0x1000 bytes:64 need:G3UniformMax].contents!=unstable.contents);
    ++gen;
    bytes[G3UniformMax-1]=9;
    G3Range full=[self uniform:0x1000 bytes:G3UniformMax need:G3UniformMax];
    bytes[G3UniformMax-1]=8;
    assert([self uniform:0x1000 bytes:G3UniformMax need:G3UniformMax].contents!=full.contents);
    assert(((uint8_t*)full.contents)[G3UniformMax-1]==9);
}
@end
int main(void) { @autoreleasepool { [[Fixture new] run]; } return 0; }
