// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <objc/runtime.h>
#include <assert.h>
#include <stdlib.h>

static const Key *g3TestKeys(G3TouchPad *pad, NSUInteger *count) {
    Ivar field=class_getInstanceVariable(G3TouchPad.class,"keys");
    assert(field);
    *count=[[pad valueForKey:@"count"] unsignedIntegerValue];
    return (const Key *)((const char *)(__bridge const void *)pad+ivar_getOffset(field));
}
static const Key *g3TestKey(G3TouchPad *pad, uint32_t button) {
    NSUInteger count;
    const Key *keys=g3TestKeys(pad,&count);
    for (NSUInteger i=2;i<count;i++) if (keys[i].button==button) return &keys[i];
    assert(0 && "missing touch control");
    abort();
}
