// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>

@interface G3PsoExactKey : NSObject <NSCopying>
@property(nonatomic,readonly,strong) NSData *data;
- (instancetype)initWithData:(NSData *)data;
@end
