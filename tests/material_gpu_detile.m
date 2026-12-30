// SPDX-License-Identifier: GPL-2.0-or-later
#import <Metal/Metal.h>
#include <assert.h>
#include "Texture.h"

static NSData *guest;
static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> library,NSString *name) {
    MTL4LibraryFunctionDescriptor *d=[MTL4LibraryFunctionDescriptor new];
    d.library=library; d.name=name;
    return d;
}
static BOOL g3Read(uintptr_t address,void *p,NSUInteger bytes) {
    if (address!=0x1000 || bytes!=guest.length) return NO;
    memcpy(p,guest.bytes,bytes);
    return YES;
}
static void orderedCompute(id<MTL4ComputeCommandEncoder> e) {
    [e barrierAfterQueueStages:MTLStageDispatch|MTLStageBlit|MTLStageVertex|MTLStageFragment
                 beforeStages:MTLStageDispatch|MTLStageBlit visibilityOptions:MTL4VisibilityOptionDevice];
}
@interface TestReplay : NSObject
@property id<MTL4CommandBuffer> commands;
@property id<MTLResidencySet> residency;
@property NSMutableArray *pins;
-(void)encoded:(NSArray *)a;
@end
@implementation TestReplay
-(void)encoded:(NSArray *)a { [_pins addObjectsFromArray:a]; }
@end
@interface TestScreen : NSObject {
@public
    TestReplay *_replay;
    id<MTLDevice> _device;
    id<MTLLibrary> _supplement;
    id<MTL4Compiler> _compiler;
    id<MTLComputePipelineState> _ps4DetilePipe;
    BOOL _pass;
}
-(unsigned)g3UploadMaterial:(id<MTLTexture>)image address:(uintptr_t)address
    size:(NSUInteger)size width:(unsigned)w height:(unsigned)h tiles:(unsigned)tiles;
@end
@implementation TestScreen
#include "MaterialGpuDetile.inc"
@end
static void run(NSString *library,unsigned w,unsigned h,unsigned pitch,MTLPixelFormat format) {
    unsigned tiles=(pitch+7)/8,n=tiles*((h+7)/8)*64;
    NSMutableData *input=[NSMutableData dataWithLength:n*4];
    uint32_t *words=input.mutableBytes;
    for(unsigned i=0;i<n;++i) words[i]=0x12345678u^(i*2654435761u);
    guest=input;
    TestScreen *s=[TestScreen new]; s->_device=MTLCreateSystemDefaultDevice(); assert(s->_device);
    id<MTLDevice> d=s->_device;
    s->_compiler=[d newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:NULL];
    s->_supplement=[d newLibraryWithURL:[NSURL fileURLWithPath:library] error:NULL];
    assert(s->_compiler && s->_supplement);
    id<MTL4CommandQueue> q=[d newMTL4CommandQueue]; assert(q);
    s->_replay=[TestReplay new];
    TestReplay *r=s->_replay;
    r.pins=[NSMutableArray array]; r.commands=[d newCommandBuffer];
    r.residency=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL]; assert(r.residency);
    id<MTL4CommandAllocator> a=[d newCommandAllocator]; assert(a);
    [q addResidencySet:r.residency]; [r.commands beginCommandBufferWithAllocator:a];
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:w height:h mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> out=[d newTextureWithDescriptor:desc]; assert(out);
    s->_pass=YES;
    assert([s g3UploadMaterial:out address:0x1000 size:n*4 width:w height:h tiles:tiles]==1);
    s->_pass=NO;
    assert([s g3UploadMaterial:out address:0x1000 size:n*4 width:w height:h tiles:tiles]==0);
    [r.commands endCommandBuffer]; [r.residency commit];
    MTL4CommitOptions *o=[MTL4CommitOptions new];
    dispatch_semaphore_t sem=dispatch_semaphore_create(0);
    [o addFeedbackHandler:^(id<MTL4CommitFeedback> f){if (f.error) NSLog(@"%@", f.error); assert(!f.error); dispatch_semaphore_signal(sem);}];
    const id<MTL4CommandBuffer> cmds[]={r.commands};
    [q commit:cmds count:1 options:o];
    assert(!dispatch_semaphore_wait(sem,dispatch_time(DISPATCH_TIME_NOW,8*NSEC_PER_SEC)));
    NSMutableData *check=[NSMutableData dataWithLength:w*h*4];
    [out getBytes:check.mutableBytes bytesPerRow:w*4 fromRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0];
    const uint32_t *result=check.bytes;
    for(unsigned y=0;y<h;++y) for(unsigned x=0;x<w;++x)
        assert(result[y*w+x]==words[64*((y/8)*tiles+x/8)+g3_spread(x)+(g3_spread(y)<<1)]);
    [r.pins removeAllObjects];
}
int main(int argc,const char **argv){ @autoreleasepool{
    if (argc!=2) return 2;
    run(@(argv[1]),521,247,576,MTLPixelFormatRGBA8Unorm);
    run(@(argv[1]),259,511,320,MTLPixelFormatRGBA8Unorm_sRGB);
    puts("Metal 4 offline RGBA8 and sRGB detile byte-exact");
}}
