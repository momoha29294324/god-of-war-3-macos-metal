// SPDX-License-Identifier: GPL-2.0-or-later
// Headless AppKit smoke test: no window, game, Metal device or image input.
#import "../packaging/ios/FPSHUD.h"
#include <assert.h>

static void tick(void) {
    NSDate *end=[NSDate dateWithTimeIntervalSinceNow:1.22];
    while (end.timeIntervalSinceNow>0)
        [NSRunLoop.currentRunLoop runUntilDate:end];
}

static NSEvent *key(unsigned short code,BOOL repeat) {
    return [NSEvent keyEventWithType:NSEventTypeKeyDown location:NSZeroPoint modifierFlags:0
        timestamp:0 windowNumber:0 context:nil characters:@"" charactersIgnoringModifiers:@""
        isARepeat:repeat keyCode:code];
}

int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        __block uint64_t count=70;
        __block uint64_t size=0;
        G3FPSHUD *hud=[[G3FPSHUD alloc] initWithSample:^G3HUDFrame { return (G3HUDFrame){.count=count,.size=size}; }];
        assert(hud.label.hidden);
        assert([hud.label isKindOfClass:G3FPSLabel.class] && !hud.label.acceptsFirstResponder);
        assert([hud.label hitTest:NSMakePoint(0,0)]==nil);
        [hud setVisible:YES];
        assert(!hud.label.hidden && [hud.label.stringValue isEqual:@"-- FPS · --"]);
        size=g3VideoOutSize(1280,720);
        count+=30;
        tick();
        double value=hud.label.stringValue.doubleValue;
        assert(value>0 && value<=31 && [hud.label.stringValue hasSuffix:@" FPS · 1280×720"]);
        size=g3VideoOutSize(1920,1080);
        tick(); // A size change alone cannot increase the FPS counter.
        assert([hud.label.stringValue isEqual:@"0.0 FPS · 1920×1080"]);
        assert(![hud consumeKeyDown:key(kVK_ANSI_W,NO)] && !hud.label.hidden);
        assert([hud consumeKeyDown:key(kVK_ANSI_F,NO)] && hud.label.hidden);
        assert([hud consumeKeyDown:key(kVK_ANSI_F,YES)] && hud.label.hidden);
        count+=1000;
        assert([hud consumeKeyDown:key(kVK_ANSI_F,NO)] && !hud.label.hidden);
        assert([hud.label.stringValue isEqual:@"-- FPS · 1920×1080"]);
        size=0;
        tick();
        assert([hud.label.stringValue isEqual:@"0.0 FPS · --"]);
        [hud setVisible:NO];
    }
    return 0;
}
