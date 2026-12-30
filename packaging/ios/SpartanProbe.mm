// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only. Run every unique candidate through Play's actual decoder and
// the Metal 4 compiler. No Play persistence, game execution or pipeline archive.
#import "MetalPipelines.h"
#include "PrebakeIndex.h"
#include <cstdio>
#include <cstdlib>

@interface G3MetalPipelines (Probe)
- (MTL4RenderPipelineDescriptor *)decode:(NSArray *)value;
- (MTL4ComputePipelineDescriptor *)decodeCompute:(NSArray *)value;
@end

static id<MTLLibrary> load(id<MTLDevice> device, NSData *bytes) {
    NSError *error = nil;
    dispatch_data_t data = dispatch_data_create(bytes.bytes, bytes.length, nullptr, ^{ (void)bytes; });
    auto lib = [device newLibraryWithData:data error:&error];
    if (!lib) NSLog(@"Metal library: %@", error);
    return lib;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 8) return 2;
        auto device = MTLCreateSystemDefaultDevice();
        if (![device supportsFamily:MTLGPUFamilyMetal4]) return 3;
        auto compiler = [device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
        NSFileHandle *file = [NSFileHandle fileHandleForReadingAtPath:@(argv[1])];
        auto read = [&](int i) {
            [file seekToFileOffset:std::strtoull(argv[i], nullptr, 10)];
            return [file readDataOfLength:std::strtoull(argv[i+1], nullptr, 10)];
        };
        NSData *guest = read(2);
        NSDictionary *native = [NSPropertyListSerialization propertyListWithData:read(4)
                                              options:0 format:nullptr error:nullptr];
        NSData *supplement = native[@"library"];
        G3PrebakeIndex index;
        if (!compiler || !file || !guest.length || !supplement.length ||
            !index.load(file.fileDescriptor, std::strtoull(argv[6], nullptr, 10),
                        std::strtoull(argv[7], nullptr, 10))) return 4;
        auto bank = [[G3PsoLibraries alloc] initWithFile:file];
        for (const auto &o : index.objects) @autoreleasepool {
            [bank addHash:o.libraryHash.data() offset:index.start + o.libraryOffset
                 size:o.libraryBytes stage:o.stage()];
        }
        auto g = load(device, guest), s = load(device, supplement);
        if (!g || !s) return 5;
        auto cache = [[G3MetalPipelines alloc] initWithDevice:device compiler:compiler guest:g supplement:s
            guestData:guest supplementData:supplement caches:[NSURL fileURLWithPath:NSTemporaryDirectory()]
            documents:nil liveImageDigest:nil seedData:nil shaderID:nil prebaked:bank];
        if (!cache) return 6;
        std::fprintf(stderr, "Metal 4 device: %s\n", device.name.UTF8String);
        char line[8192];
        size_t n = 0;
        while (std::fgets(line, sizeof(line), stdin)) @autoreleasepool {
            NSData *data = [NSData dataWithBytes:line length:std::strlen(line)];
            NSArray *d = [NSJSONSerialization JSONObjectWithData:data options:0 error:nullptr];
            bool compute = [d.firstObject isEqual:@"C"];
            NSError *error = nil;
            id pso = nil;
            if (compute) {
                auto desc = [cache decodeCompute:d];
                if (!desc) return 7;
                pso = [compiler newComputePipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
            } else {
                auto desc = [cache decode:d];
                if (!desc) return 8;
                pso = [compiler newRenderPipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
            }
            if (!pso) NSLog(@"Metal rejected candidate %zu: %@", n, error);
            std::puts(pso ? "ok" : "rejected");
            if (!(++n % 1000)) std::fprintf(stderr, "Probed %zu\n", n);
        }
        return std::ferror(stdin) || std::ferror(stdout) ? 9 : 0;
    }
}
