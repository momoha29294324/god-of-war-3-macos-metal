// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>

static NSString *const G3PresentRingErrorDomain=@"GOW3.Metal4.PresentRing";

typedef NS_ENUM(NSInteger,G3PresentRingError) {
    G3RingQueue=1, G3RingCommandBuffer, G3RingEvent, G3RingTexture, G3RingAllocator,
};

static inline BOOL g3RingFailure(NSError **error,G3PresentRingError code,NSString *resource,NSError *underlying) {
    if (error) {
        NSMutableDictionary *info=[@{NSLocalizedDescriptionKey:
            [NSString stringWithFormat:@"Metal 4 三缓冲初始化失败：%@",resource]} mutableCopy];
        if (underlying) info[NSUnderlyingErrorKey]=underlying;
        *error=[NSError errorWithDomain:G3PresentRingErrorDomain code:code userInfo:info];
    }
    return NO;
}
