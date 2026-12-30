// SPDX-License-Identifier: GPL-2.0-or-later
// With an iPhone simulator booted, from the repository root:
// xcrun -sdk iphonesimulator clang -target arm64-apple-ios26.0-simulator -fobjc-arc -fblocks tests/ios_touch_swipe.m -framework UIKit -framework CoreGraphics -framework QuartzCore -framework Foundation -framework GameController -framework CoreHaptics -framework AVFAudio -o /tmp/g3-swipe-test
// xcrun simctl spawn booted /tmp/g3-swipe-test
#import "../packaging/ios/TouchPad.m"
#import "ios_touch_keys.h"
#include <assert.h>

// Drive UIKit timestamps and the guest poll clock independently of simulator load.
static uint64_t nowMS=1000;
#define GOW3_IOS_PLAY 1
#define clock_gettime_nsec_np(clock) (nowMS*NSEC_PER_MSEC)
#import "../packaging/ios/Controller.m"
#undef clock_gettime_nsec_np
const char *runtime_symbol(const char *name) { return name; }
G3MobileState g3_mobile_state(void) { return (G3MobileState){.active=true}; }

@interface Finger : UITouch
@property(nonatomic) CGPoint point;
@property(nonatomic) NSTimeInterval time;
@end
@implementation Finger
- (CGPoint)locationInView:(UIView *)view { return _point; }
- (NSTimeInterval)timestamp { return _time; }
@end

// Count requests to UIKit without depending on a physical haptic motor.
@interface ImpactProbe : NSObject
@property(nonatomic) NSUInteger count;
@property(nonatomic) CGFloat intensity;
@end
@implementation ImpactProbe
- (void)impactOccurredWithIntensity:(CGFloat)value { _count++; _intensity=value; }
- (void)prepare {}
@end

@interface Stroke : UIEvent
@property(nonatomic,copy) NSArray<UITouch *> *samples;
@end
@implementation Stroke
- (NSArray<UITouch *> *)coalescedTouchesForTouch:(UITouch *)touch { return _samples; }
@end

static NSSet *at(Finger *finger, double x, double y) {
    finger.point=CGPointMake(x,y);
    finger.time=nowMS/1000.;
    return [NSSet setWithObject:finger];
}
static PadData poll(uint8_t x, uint8_t y) {
    PadData data;
    assert(readState(PAD_HANDLE,&data)==0);
    assert(data.right_x==x && data.right_y==y);
    return data;
}

static void checkLeftBase(G3TouchPad *pad, Finger *l, double radius) {
    [pad touchesBegan:at(l,150,220) withEvent:nil];
    [pad touchesMoved:at(l,190,220) withEvent:nil];
    assert(poll(128,128).left_x==255);
    // A full push inside the ring must return to neutral at the landing point.
    [pad touchesMoved:at(l,150,220) withEvent:nil];
    assert(poll(128,128).left_x==128);
    [pad touchesMoved:at(l,250,220) withEvent:nil];
    assert(poll(128,128).left_x==255);
    [pad touchesMoved:at(l,250-radius,220) withEvent:nil];
    assert(poll(128,128).left_x==128);
    [pad touchesMoved:at(l,250-radius-16,220) withEvent:nil];
    assert(poll(128,128).left_x==0);
    [pad touchesEnded:at(l,250-radius-16,220) withEvent:nil];
    assert(poll(128,128).left_x==128);
}

int main(void) { @autoreleasepool {
    opened=true;
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    [prefs removeObjectForKey:layoutKey];
    [prefs removeObjectForKey:@"G3PadHidden"];
    G3TouchPad *pad=[[G3TouchPad alloc] initWithFrame:CGRectMake(0,0,800,360)];
    [pad setNeedsLayout]; [pad layoutIfNeeded];
    CGPoint cross=g3TestKey(pad,BTN_CROSS)->center;
    assert(pad.traitCollection.userInterfaceIdiom==UIUserInterfaceIdiomPhone);
    Finger *r=[Finger new], *l=[Finger new], *button=[Finger new];

    // Sliding off a button releases it without starting a dodge.
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    [pad touchesMoved:at(button,500,145) withEvent:nil];
    assert(poll(128,128).buttons==BTN_CROSS);
    assert(!poll(128,128).buttons);
    [pad touchesEnded:at(button,500,145) withEvent:nil];
    assert(!poll(128,128).buttons);

    // Use asymmetric insets so the screen midpoint differs from the pad's.
    // Include the first and last screen columns, bottom inset and buttons.
    UIView *host=[[UIView alloc] initWithFrame:CGRectMake(0,0,908,388)];
    [host addSubview:pad];
    pad.frame=CGRectMake(58,6,800,360);
    [pad layoutIfNeeded];
    assert([host hitTest:CGPointMake(453,387) withEvent:nil]!=pad);
    int starts=0, buttons=0;
    for (int sy=0;sy<=390;sy+=30) for (int sx=454;sx<=934;sx+=30) {
        CGPoint screen=CGPointMake(MIN(sx,907),MIN(sy,387));
        assert([host hitTest:screen withEvent:nil]==pad);
        CGPoint p=[pad convertPoint:screen fromView:host];
        double x=p.x,y=p.y;
        uint32_t key=CGRectContainsPoint(pad.bounds,p) ? [pad buttonAt:p] : 0;
        [pad touchesBegan:at(r,x,y) withEvent:nil];
        assert(poll(128,128).buttons==key);
        nowMS+=10;
        [pad touchesMoved:at(r,x-5,y) withEvent:nil];
        if (key) {
            buttons++;
            assert(poll(128,128).buttons==[pad buttonAt:r.point]);
        } else {
            starts++;
            assert(!poll(0,128).buttons);
        }
        [pad touchesEnded:at(r,x-5,y) withEvent:nil];
        assert(!poll(key ? 128 : 0,128).buttons);
    }
    assert(starts>0 && buttons>0);
    printf("Right half: %d swipe starts, %d button starts\n",starts,buttons);
    [pad reset];
    [pad touchesBegan:at(l,395,140) withEvent:nil];
    [pad touchesMoved:at(l,425,140) withEvent:nil];
    assert(poll(128,128).left_x==255);
    [pad reset];
    pad.controlsHidden=YES;
    assert([host hitTest:CGPointMake(907,387) withEvent:nil]!=pad);
    pad.controlsHidden=NO;
    [pad editLayoutWithCompletion:^{}];
    assert([host hitTest:CGPointMake(907,387) withEvent:nil]!=pad);
    [pad finishEditing:NO];
    [pad removeFromSuperview];
    pad.frame=CGRectMake(0,0,800,360);
    [pad layoutIfNeeded];

    // No lift or frame callback is needed.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    nowMS+=12;
    [pad touchesMoved:at(r,507,145) withEvent:nil];
    poll(255,128);
    nowMS+=18;
    [pad touchesEnded:at(r,508,145) withEvent:nil];
    nowMS+=101;
    poll(255,128);
    nowMS++;
    poll(128,128);

    // The entire gesture fits between reads, with only an end position.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    nowMS+=14;
    [pad touchesEnded:at(r,500,125) withEvent:nil];
    nowMS+=85;
    poll(128,0);
    nowMS+=35;
    poll(128,128);
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesEnded:at(r,500,165) withEvent:nil];
    nowMS+=120;
    poll(128,128);

    // Sweep all first-poll offsets through a 24 Hz interval, including the
    // multi-sample scePadRead entry point. Only the right stick is extended.
    for (unsigned delay=0;delay<=42;delay++) {
        [pad touchesBegan:at(r,500,145) withEvent:nil];
        nowMS+=8;
        [pad touchesEnded:at(r,507,145) withEvent:nil];
        nowMS+=delay;
        PadData samples[2];
        assert(readPad(PAD_HANDLE,samples,2)==1);
        assert(samples[0].right_x==255 && samples[0].right_y==128);
        nowMS+=42;
        poll(255,128);
        nowMS+=78-delay;
        poll(128,128);
    }

    checkLeftBase(pad,l,61.6);
    [pad editLayoutWithCompletion:^{}];
    [pad selectControl:G3TouchLeft];
    [pad changeSelection:@{@"size":@1.45}];
    [pad finishEditing:YES];
    checkLeftBase(pad,l,61.6*1.45);
    [pad editLayoutWithCompletion:^{}];
    [pad selectControl:G3TouchLeft];
    [pad restoreSelection:NO];
    [pad finishEditing:YES];
    checkLeftBase(pad,l,61.6);

    // Alternate across the landing point without lifting either thumb.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesBegan:at(l,150,220) withEvent:nil];
    nowMS+=300;
    for (int i=0;i<8;i++) {
        nowMS+=20;
        [pad touchesMoved:at(r,i%2 ? 493 : 507,145) withEvent:nil];
        [pad touchesMoved:at(l,i%2 ? 134 : 166,220) withEvent:nil];
        uint8_t x=i%2 ? 0 : 255;
        PadData current=poll(x,128);
        assert(current.left_x==x && current.left_y==128 && !current.buttons);
    }
    [pad touchesEnded:at(r,493,145) withEvent:nil];
    [pad touchesEnded:at(l,134,220) withEvent:nil];
    assert(poll(0,128).left_x==128);
    nowMS+=120;

    // Rotate the left stick twice without lifting or crossing its dead zone.
    [pad touchesBegan:at(l,150,220) withEvent:nil];
    for (int i=0;i<32;i++) {
        nowMS+=16;
        double angle=i*M_PI/8, dx=cos(angle), dy=sin(angle);
        [pad touchesMoved:at(l,150+16*dx,220+16*dy) withEvent:nil];
        PadData current=poll(128,128);
        assert(current.left_x==g3_touch_axis(dx) && current.left_y==g3_touch_axis(dy));
    }
    [pad touchesEnded:at(l,166,220) withEvent:nil];
    assert(poll(128,128).left_y==128);

    // A long drag follows the finger. Neither a held tilt nor its release
    // should replay a stale direction.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesMoved:at(r,610,145) withEvent:nil];
    poll(255,128);
    nowMS+=150;
    poll(255,128);
    [pad touchesMoved:at(r,598,145) withEvent:nil];
    poll(0,128);
    nowMS+=150;
    [pad touchesEnded:at(r,598,145) withEvent:nil];
    poll(128,128);

    // An explicit return to center or a new touch cuts the pulse short.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesMoved:at(r,505,145) withEvent:nil];
    poll(255,128);
    [pad touchesMoved:at(r,500,145) withEvent:nil];
    poll(128,128);
    [pad touchesEnded:at(r,495,145) withEvent:nil];
    poll(0,128);
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    poll(128,128);
    [pad touchesCancelled:at(r,500,145) withEvent:nil];

    // A diagonal peak coalesced into a return to center is not the second R3 tap.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesEnded:at(r,501,145) withEvent:nil];
    nowMS+=70;
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    Finger *peak=[Finger new];
    nowMS+=10;
    at(peak,524,177);
    nowMS+=10;
    Stroke *stroke=[Stroke new];
    stroke.samples=@[peak,r];
    [pad touchesEnded:at(r,500,145) withEvent:stroke];
    assert(!poll(204,230).buttons);
    [pad reset];
    for (int i=0;i<2;i++) {
        [pad touchesBegan:at(r,500,145) withEvent:nil];
        [pad touchesEnded:at(r,503,145) withEvent:nil];
        nowMS+=60;
    }
    assert(poll(128,128).buttons==BTN_R3);
    assert(!poll(128,128).buttons);

    // Keep the latest left stick and buttons even if the right flick ended.
    [pad touchesBegan:at(l,150,220) withEvent:nil];
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    nowMS+=12;
    [pad touchesMoved:at(r,480,145) withEvent:nil];
    [pad touchesEnded:at(r,480,145) withEvent:nil];
    [pad touchesMoved:at(l,220,220) withEvent:nil];
    PadData data=poll(0,128);
    assert(data.buttons==BTN_CROSS && data.left_x==255 && data.left_y==128);
    [pad touchesEnded:at(button,cross.x,cross.y) withEvent:nil];
    assert(!poll(0,128).buttons);

    // New swipes supersede old ones. Cancellation and hiding clear the pulse.
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesMoved:at(r,500,155) withEvent:nil];
    poll(128,255);
    [pad touchesCancelled:at(r,500,155) withEvent:nil];
    poll(128,128);
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesEnded:at(r,520,145) withEvent:nil];
    pad.hidden=YES;
    assert(poll(128,128).left_x==128);
    pad.hidden=NO;

    // A quick tap between reads registers once, with immediate feedback.
    ImpactProbe *probe=[ImpactProbe new];
    [pad setValue:probe forKey:@"feedback"];
    for (NSNumber *level in @[@0,@.25,@1]) {
        [prefs setObject:level forKey:G3ButtonFeedbackKey];
        NSUInteger previous=probe.count;
        [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
        [pad touchesEnded:at(button,cross.x,cross.y) withEvent:nil];
        assert(poll(128,128).buttons==BTN_CROSS);
        assert(!poll(128,128).buttons);
        assert(probe.count==previous+(level.doubleValue>0));
        assert(probe.intensity==level.doubleValue);
    }
    [prefs removeObjectForKey:G3ButtonFeedbackKey];
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    [pad touchesEnded:at(button,cross.x+3,cross.y) withEvent:nil];
    assert(probe.count==3 && probe.intensity==1);
    assert(poll(128,128).buttons==BTN_CROSS);
    assert(!poll(128,128).buttons);
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    [pad touchesEnded:at(button,cross.x,cross.y-5) withEvent:nil];
    assert(poll(128,128).buttons==BTN_CROSS);
    assert(probe.count==4);
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    [pad touchesCancelled:at(button,cross.x,cross.y) withEvent:nil];
    assert(!poll(128,128).buttons);

    // A held press can slide between buttons without moving the stick.
    CGPoint square=g3TestKey(pad,BTN_SQUARE)->center;
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    assert(poll(128,128).buttons==BTN_CROSS);
    nowMS+=300;
    [pad touchesMoved:at(button,cross.x-5,cross.y) withEvent:nil];
    assert(poll(128,128).buttons==BTN_CROSS);
    [pad touchesMoved:at(button,square.x,square.y) withEvent:nil];
    assert(poll(128,128).buttons==BTN_SQUARE);
    [pad touchesEnded:at(button,square.x,square.y) withEvent:nil];
    assert(!poll(128,128).buttons);

    // A separate finger can start a swipe while the button finger moves.
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    [pad touchesMoved:at(button,cross.x+5,cross.y) withEvent:nil];
    [pad touchesBegan:at(r,500,145) withEvent:nil];
    [pad touchesMoved:at(r,500,155) withEvent:nil];
    assert(poll(128,255).buttons==BTN_CROSS);
    [pad touchesMoved:at(button,500,145) withEvent:nil];
    assert(!poll(128,255).buttons);
    [pad touchesEnded:at(r,500,155) withEvent:nil];
    [pad touchesEnded:at(button,500,145) withEvent:nil];
    assert(!poll(128,255).buttons);
    // A new button press stops the previous flick even inside its 120 ms window.
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    assert(poll(128,128).buttons==BTN_CROSS);
    [pad touchesEnded:at(button,cross.x,cross.y) withEvent:nil];
    assert(!poll(128,128).buttons);

    // Coalesced motion on a button is still a single button press.
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    at(peak,500,145);
    stroke.samples=@[peak,button];
    [pad touchesEnded:at(button,cross.x,cross.y) withEvent:stroke];
    assert(poll(128,128).buttons==BTN_CROSS);
    assert(!poll(128,128).buttons);
    [pad touchesBegan:at(button,cross.x,cross.y) withEvent:nil];
    pad.hidden=YES;
    assert(!poll(128,128).buttons);
    puts("iPhone swipe to guest pad tests passed");
    return 0;
} }
