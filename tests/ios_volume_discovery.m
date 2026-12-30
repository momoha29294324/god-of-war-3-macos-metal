// SPDX-License-Identifier: GPL-2.0-or-later
#import "Volumes.h"
#import <Foundation/Foundation.h>
#include <assert.h>

int main(int argc,const char **argv) { @autoreleasepool {
    assert(argc==7);
    NSDictionary *pins=[NSDictionary dictionaryWithContentsOfFile:@(argv[1])];
    NSURL *renamed=[NSURL fileURLWithPath:@(argv[2])];
    NSURL *changed=[NSURL fileURLWithPath:@(argv[3])];
    NSURL *game=[NSURL fileURLWithPath:@(argv[4])];
    NSURL *wrong=[NSURL fileURLWithPath:@(argv[5])];
    NSURL *symlink=[NSURL fileURLWithPath:@(argv[6])];
    assert(G3ProbeVolume(renamed,pins)==G3VolumeMatchingGraphics);
    assert(G3VerifyGraphicsCandidate(renamed,pins));
    assert(G3ProbeVolume(changed,pins)==G3VolumeMatchingGraphics);
    assert(G3VerifyGraphicsCandidate(changed,pins)); // Legacy discovery defers the full scan to load.
    assert([G3ShaderFingerprint(renamed) isEqual:G3ShaderFingerprint(changed)]);
    assert([G3GraphicsImageSHA256(renamed) isEqual:pins[@"shader_image_sha256"]]);
    assert(![G3GraphicsImageSHA256(changed) isEqual:pins[@"shader_image_sha256"]]);
    assert(G3ProbeVolume(game,pins)==G3VolumeGame);
    assert(G3ProbeVolume(wrong,pins)==G3VolumeGraphics);
    assert(!G3VerifyGraphicsCandidate(wrong,pins));
    assert(G3ProbeVolume(symlink,pins)==G3VolumeUnknown);
    assert(!G3VerifyGraphicsCandidate(symlink,pins));
    puts("volume content fixtures PASS");
    return 0;
}}
