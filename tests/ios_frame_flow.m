// SPDX-License-Identifier: GPL-2.0-or-later
#import "FrameFlow.h"
#import "MetalSubmit.h"
#include <assert.h>

// A translating textured surface. The expected midpoint is four pixels
// from either input. Neither replaying a source nor averaging them passes.
enum { W=320,H=192 };
static uint32_t pixels[H][W];
static int image(int x,int y) {
    return 120+50*sin(.22*x)+38*cos(.18*y+.12*x)+28*sin(.15*y-.08*x);
}
int main(void) {
    @autoreleasepool {
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        NSError *error=nil;
        id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
        id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
        id<MTLLibrary> lib=g3FlowLibrary(device,&error);
        assert(lib && compiler && queue && !error);
        FgFlow *flow=fg_flow_new(device,compiler,lib,W,H,&error);
        assert(flow && !error);
        MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
            width:W height:H mipmapped:NO];
        desc.storageMode=MTLStorageModeShared;
        desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
        id<MTLTexture> input=[device newTextureWithDescriptor:desc],output=[device newTextureWithDescriptor:desc];
        [flow->resident addAllocation:input];
        [flow->resident addAllocation:output];
        [flow->resident commit];
        int previous=0;
        const int sequence[]={1,2,3,4,6,7,8};
        for (unsigned i=0;i<sizeof sequence/sizeof *sequence;i++) {
            int frame=sequence[i],shift=8*frame;
            for (int y=0;y<H;y++) for (int x=0;x<W;x++)
                pixels[y][x]=0xff000000u | (uint32_t)image(x-shift,y)*0x10101u;
            [input replaceRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0 withBytes:pixels bytesPerRow:W*4];
            id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
            id<MTL4CommandBuffer> commands=[device newCommandBuffer];
            [commands beginCommandBufferWithAllocator:allocator];
            int result=fg_flow_encode(commands,flow,input,output,frame,previous,frame==8);
            assert(result==(previous && previous+1==frame && frame!=8));
            [commands endCommandBuffer];
            dispatch_semaphore_t ready=dispatch_semaphore_create(0);
            MTL4CommitOptions *options=[MTL4CommitOptions new];
            [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
                (void)allocator;
                assert(!feedback.error);
                dispatch_semaphore_signal(ready);
            }];
            assert(g3CommitMetal4(queue,&commands,1,options,NO,NULL,nil,nil));
            assert(!dispatch_semaphore_wait(ready,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
            previous=frame;
            if (!result) continue;
            [output getBytes:pixels bytesPerRow:W*4 fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
            double errorSum=0, sourceError=0, blendError=0;
            for (int y=16;y<H-16;y++) for (int x=16;x<W-16;x++) {
                int mid=image(x-shift+4,y),a=image(x-shift+8,y),b=image(x-shift,y);
                errorSum+=abs((int)(pixels[y][x]&255)-mid);
                sourceError+=abs(b-mid);
                blendError+=abs((a+b)/2-mid);
            }
            fprintf(stderr,"flow %d midpoint MAE %.2f, source %.2f, blend %.2f\n",frame,
                    errorSum/((W-32)*(H-32)),sourceError/((W-32)*(H-32)),blendError/((W-32)*(H-32)));
            assert(errorSum<sourceError && errorSum<blendError);
        }
    }
}
