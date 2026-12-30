// SPDX-License-Identifier: GPL-2.0-or-later
#import "CrashDiagnostic.h"
#include <assert.h>

int main(int argc,char **argv) { @autoreleasepool {
    assert(argc==2 && g3_mobile_log_start(argv[1]));
    NSDictionary *leaf=@{@"binaryName":@"GOW3",@"offsetIntoBinaryTextSegment":@42,
                         @"binaryUUID":@"12345678-1111-2222-3333-1234567890AB",@"address":@123456789};
    NSDictionary *path=@{@"binaryName":@"/private/game",@"offsetIntoBinaryTextSegment":@1,@"subFrames":@[leaf]};
    NSDictionary *root=@{@"binaryName":@"MetalFX",@"offsetIntoBinaryTextSegment":@16,
                         @"binaryUUID":@"not-a-uuid",@"subFrames":@[path]};
    g3LogCrashFrames(@{@"callStacks":@[
        @{@"threadAttributed":@NO,@"callStackRootFrames":@[leaf]},
        @{@"threadAttributed":@YES,@"callStackRootFrames":@[root]}]});
    return 0;
}}
