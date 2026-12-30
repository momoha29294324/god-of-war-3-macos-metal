// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include "MobileLog.h"

// MetricKit can deliver a crash after a later launch. Keep only the
// attributed thread, module names, image UUIDs and relative text offsets.
// Never persist absolute addresses, paths, exception text or the raw JSON.
static inline void g3LogCrashFrames(NSDictionary *tree) {
    NSCharacterSet *invalid=[[NSCharacterSet characterSetWithCharactersInString:
        @"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"] invertedSet];
    for (NSDictionary *stack in tree[@"callStacks"]) {
        if (![stack[@"threadAttributed"] boolValue]) continue;
        NSArray *frames=stack[@"callStackRootFrames"];
        for (unsigned i=0;i<64 && frames.count;++i) {
            NSDictionary *frame=frames.firstObject;
            frames=frame[@"subFrames"];
            NSString *name=frame[@"binaryName"];
            NSNumber *offset=frame[@"offsetIntoBinaryTextSegment"];
            NSString *uuid=frame[@"binaryUUID"];
            if (![name isKindOfClass:NSString.class] || !name.length || name.length>80 ||
                [name rangeOfCharacterFromSet:invalid].location!=NSNotFound ||
                ![offset isKindOfClass:NSNumber.class]) continue;
            NSUUID *image=[uuid isKindOfClass:NSString.class] ? [[NSUUID alloc] initWithUUIDString:uuid] : nil;
            g3_mobile_log("crash-frame index=%u image=%s offset=0x%llx uuid=%s",
                          i,name.UTF8String,offset.unsignedLongLongValue,image.UUIDString.UTF8String ?: "-");
        }
        break;
    }
}
