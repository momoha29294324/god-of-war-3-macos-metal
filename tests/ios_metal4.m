// SPDX-License-Identifier: GPL-2.0-or-later
// Check the iOS renderer offscreen on an Apple Silicon Mac with Metal 4.
#import <AppKit/AppKit.h>
#import "Screen.h"
#import "Volumes.h"

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 6) return 2;
        NSDictionary *pins = [NSDictionary dictionaryWithContentsOfFile:@(argv[3])];
        NSString *problem = nil;
        NSMutableDictionary *assets = [G3ReadVolumes([NSURL fileURLWithPath:@(argv[1])],
            [NSURL fileURLWithPath:@(argv[2])], pins, &problem) mutableCopy];
        if (!assets) { NSLog(@"%@", problem); return 3; }
        setenv("G3_RENDER_READBACK_PROBE","1",1); // This test explicitly requires CPU probe pixels.
        G3Screen *screen = [G3Screen new];
        NSLog(@"GPU %@, Metal 4 support %d", screen.device.name, [screen.device supportsFamily:MTLGPUFamilyMetal4]);
        NSError *error = nil;
        if (![screen prepare:assets error:&error]) { NSLog(@"Library or pipeline: %@", error); return 4; }
        NSLog(@"Prepared %lu functions from iOS shaders.img", (unsigned long)[assets[@"programs"] count]);
        for (int i = 0; i < 2; ++i) {
            @autoreleasepool {
                NSUInteger w = i ? 270 : 640, h = i ? 480 : 360;
                MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                   width:w height:h mipmapped:NO];
                desc.storageMode = MTLStorageModeShared;
                desc.usage = MTLTextureUsageRenderTarget;
                id<MTLTexture> target = [screen.device newTextureWithDescriptor:desc];
                dispatch_semaphore_t ready = dispatch_semaphore_create(0);
                __block NSError *failed = nil;
                if (![screen render:target drawable:nil completion:^(NSError *feedback) {
                    failed = feedback;
                    dispatch_semaphore_signal(ready);
                } error:&error]) { NSLog(@"Encode: %@", error); return 5; }
                if (dispatch_semaphore_wait(ready, dispatch_time(DISPATCH_TIME_NOW, 20*NSEC_PER_SEC))) return 6;
                if (failed) { NSLog(@"Commit: %@", failed); return 7; }
                NSMutableData *pixels = [NSMutableData dataWithLength:w*h*4];
                [target getBytes:pixels.mutableBytes bytesPerRow:w*4 fromRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0];
                const uint8_t *bgra = pixels.bytes;
                int lo = 255, hi = 0;
                for (NSUInteger k=0; k<w*h*4; k+=4) {
                    if (bgra[k+3] != 255) return 8;
                    lo = MIN(lo, bgra[k+2]);
                    hi = MAX(hi, bgra[k+2]);
                }
                printf("Metal 4 readback %lux%lu red range %d..%d\n", (unsigned long)w, (unsigned long)h, lo, hi);
                if (hi-lo < 24) return 9;
            }
        }
        G3BootReport report = {0};
        G3Display display = screen.display;
        display.preview = [pins[@"preview"] boolValue];
        int code = gow3_ios_boot(argv[4],argv[1],argv[5],display,&report);
        printf("Darwin boot: result=%d modules=%llu functions=%llu entry=%#llx video=%d draws=%llu flips=%llu pending=%s error=%s\n",
               code,report.modules,report.functions,report.entry,report.video_open,report.draws,report.flips,report.missing,report.error);
        if (code != 0 || report.missing[0] || report.modules != 2 || !report.entry || !report.video_open || !report.draws || !report.flips ||
            report.functions != [pins[@"functions"] unsignedLongLongValue]) return 10;
        if (display.preview && (code || !report.preview_complete)) return 14;
        NSData *frame = screen.firstFrame;
        if (frame.length != 1280*720*4) return 11;
        // Store a GPU readback from the game draw. The earlier UI art is
        // a separate pipeline and cannot qualify for this check.
        NSBitmapImageRep *image = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
            pixelsWide:1280 pixelsHigh:720 bitsPerSample:8 samplesPerPixel:3 hasAlpha:NO isPlanar:NO
            colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:1280*3 bitsPerPixel:24];
        const uint8_t *source = frame.bytes;
        for (NSUInteger k=0;k<1280*720;k++) for (NSUInteger c=0;c<3;c++)
            image.bitmapData[k*3+c] = source[k*4+2-c];
        NSString *path = [pins[@"part"] boolValue] ? @"metal4-part.png" :
                         [assets[@"compact"] boolValue] ? @"metal4-compact.png" : @"metal4-full.png";
        NSData *png = [image representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
        if (![png writeToFile:path atomically:YES]) return 12;
        if (!display.preview && (screen.depthChecks!=2 || screen.postPasses<3)) return 13;
        if (display.preview) puts("PASS: first textured frame delivered to VideoOut");
        else printf("PASS: %u depth checks and %u color post-processing passes. Gameplay not verified.\n",
                    screen.depthChecks, screen.postPasses);
        return 0;
    }
}
