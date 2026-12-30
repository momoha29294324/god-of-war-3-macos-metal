// SPDX-License-Identifier: GPL-2.0-or-later
#import "Volumes.h"
#import <Foundation/Foundation.h>
#include <assert.h>

int main(int argc,const char **argv) { @autoreleasepool {
    assert(argc==8);
    NSDictionary *pins=[NSDictionary dictionaryWithContentsOfFile:@(argv[1])];
    NSURL *rom=[NSURL fileURLWithPath:@(argv[2])];
    NSURL *canonical=[NSURL fileURLWithPath:@(argv[3])];
    NSURL *compatible=[NSURL fileURLWithPath:@(argv[4])];
    NSURL *unsupported=[NSURL fileURLWithPath:@(argv[5])];
    NSURL *bundle=[NSURL fileURLWithPath:@(argv[6])];
    NSURL *badBundle=[NSURL fileURLWithPath:@(argv[7])];
    NSURL *seed=[bundle URLByAppendingPathComponent:@"pso_manifest.tsv"];
    NSData *bytes=[NSData dataWithContentsOfURL:seed];
    NSString *problem=nil;
    assert(bytes.length);
    for (NSURL *graphics in @[canonical,compatible]) {
        assert(G3VerifyGraphicsCandidate(graphics,pins));
        assert(G3ProbeVolume(graphics,pins)==G3VolumeMatchingGraphics);
        NSDictionary *selected=G3ReadVolumesWithBundle(rom,graphics,pins,bundle,&problem);
        assert(selected && [selected[@"psoSeed"] isEqual:bytes]);
        assert([selected[@"psoShaderID"] isEqual:pins[@"shader_id"]]);
        assert([selected[@"pairedShaderIdentity"] isEqual:pins[@"legacy_graphics"][@"shader_image_sha256"]]);
        assert(!G3ReadVolumesWithBundle(rom,graphics,pins,nil,&problem));
        assert(!G3ReadVolumesWithBundle(rom,graphics,pins,badBundle,&problem));
    }
    assert(!G3VerifyGraphicsCandidate(unsupported,pins));
    assert(!G3ReadVolumesWithBundle(rom,unsupported,pins,bundle,&problem));
    NSMutableDictionary *bad=[pins mutableCopy];
    bad[@"shader_id"]=[@"" stringByPaddingToLength:64 withString:@"f" startingAtIndex:0];
    assert(!G3ReadVolumesWithBundle(rom,canonical,bad,bundle,&problem));
    [bad removeObjectForKey:@"legacy_graphics"];
    assert(!G3VerifyGraphicsCandidate(compatible,bad));
    puts("signed bundle PSO migration fixture PASS");
    return 0;
}}
