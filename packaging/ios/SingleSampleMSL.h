// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>

// The GNM descriptor still says 2D MSAA. SPIRV-Cross emits a read at
// a sample index modulo the sample count. With a single physical sample the
// exact same texel is read at mip zero. Keep coordinates and swizzles.
// Reject another spelling or access pattern instead of treating a sample
// number as a mip level.
static inline NSString *g3SingleSampleMSL(NSString *source) {
    if (![source containsString:@"texture2d_ms<"]) return source;
    static NSString *const prefix=@"texture2d_ms<float> ";
    NSMutableString *result=[source mutableCopy];
    for (;;) {
        NSRange start=[result rangeOfString:@"texture2d_ms<"];
        if (start.location==NSNotFound) return result;
        NSRange rest=NSMakeRange(start.location,result.length-start.location);
        if ([result rangeOfString:prefix options:NSAnchoredSearch range:rest].location==NSNotFound)
            return nil;
        NSUInteger pos=start.location+prefix.length;
        NSRange nameEnd=[result rangeOfString:@" " options:0 range:NSMakeRange(pos,result.length-pos)];
        if (nameEnd.location==NSNotFound || nameEnd.location<=pos) return nil;
        NSString *name=[result substringWithRange:NSMakeRange(pos,nameEnd.location-pos)];
        if ([name rangeOfString:@"^fs_img[0-9]+$" options:NSRegularExpressionSearch].location==NSNotFound)
            return nil;
        // Include constant and loop-indexed reads, even inside expressions.
        // Require modulo by THIS texture's count. Only these side-effect-free
        // index expressions can be discarded when that count is one.
        NSString *pattern=[NSString stringWithFormat:
            @"(\\b%@\\.read\\([^;\\n]*?), (?:gl_SampleID|[01]u|_[0-9]+) %% uint\\(%@\\.get_num_samples\\(\\)\\)\\)",name,name];
        NSRegularExpression *read=[NSRegularExpression regularExpressionWithPattern:pattern options:0 error:nil];
        NSUInteger reads=[result componentsSeparatedByString:[name stringByAppendingString:@".read("]].count-1;
        if (!reads || [read replaceMatchesInString:result options:0 range:NSMakeRange(0,result.length)
                                        withTemplate:@"$1, 0u)"]!=reads) return nil;
        [result replaceCharactersInRange:NSMakeRange(start.location,prefix.length)
                               withString:@"texture2d<float, access::read> "];
    }
}
