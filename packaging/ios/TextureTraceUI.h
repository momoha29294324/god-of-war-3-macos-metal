// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#import "TextureTrace.h"

#if TARGET_OS_IOS
static inline NSURL *g3TraceReportURL(void) {
    NSURL *root=[NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    return [root URLByAppendingPathComponent:@"TextureTrace.json"];
}
#else
NSURL *g3TraceReportURL(void);
#endif

static inline NSString *g3TraceLabel(G3TraceState state) {
    switch (state) {
        case G3TraceOff: return @"关闭";
        case G3TraceRecording: return @"记录中，待抓取";
        case G3TraceRequested: return @"等待下一帧";
        case G3TraceCapturing: return @"正在比对";
        case G3TraceSaved: return @"报告已保存";
        case G3TraceEmpty: return @"已保存，无可比对材质";
        case G3TraceFailed: return @"导出失败";
        case G3TraceExpired: return @"记录已超时";
    }
}
static NSString *const g3TraceHelp=@"画面已异常时，点「抓取下一帧」保存 JSON。要追踪文件来源，请先点「开始记录」，再读档，120 秒内回来抓取。绑定失败时自动保存。新报告会覆盖上一次。";
