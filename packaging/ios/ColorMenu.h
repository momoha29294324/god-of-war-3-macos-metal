// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include "VideoColor.h"

static NSString *const g3ColorNames[G3ColorCount]={
    [G3ShadowBoost]=@"暗部增强", [G3Gamma]=@"Gamma", [G3Contrast]=@"对比度", [G3Saturation]=@"饱和度"
};

static inline NSString *g3ColorLabel(unsigned i,unsigned n) {
    NSString *title=i==G3ShadowBoost ? @[@"关闭",@"低",@"中",@"高"][n] :
                    [NSString stringWithFormat:@"%u%%",n];
    return n==g3ColorOptions[i].initial ? [title stringByAppendingString:@"（默认）"] : title;
}
