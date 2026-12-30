// SPDX-License-Identifier: GPL-2.0-or-later
#import "TouchPad.h"
#import "PadEditor.h"
#import "PadArtwork.h"
#include "TouchStick.h"
#include "PadSwipe.h"
#include "StickDrawing.h"
#import <GameController/GameController.h>
#include "../../src/runtime_pad_types.h"
extern void g3_queue_pad_tap(uint32_t);
extern void g3_clear_pad_taps(uint32_t);
extern void g3_set_pad(uint32_t, uint8_t, uint8_t, uint8_t, uint8_t);

typedef struct {
    CGPoint center;
    CGFloat radius;
    uint32_t button;
    __unsafe_unretained NSString *title;
    CGFloat hitRadius, opacity, scale;
    BOOL hidden;
} Key;

static const CGFloat G3PadButtonRadius=26;
static NSString *const layoutKey=@"G3TouchLayouts";
static NSString *controlID(Key key, NSUInteger index) {
    if (index<2) return index ? @"rightStick" : @"leftStick";
    return [NSString stringWithFormat:@"%u",key.button];
}
static NSString *controlName(Key key, NSUInteger index) {
    if (index<2) return index ? @"右摇杆" : @"左摇杆";
    if (key.button==BTN_OPTIONS) return @"选项";
    return key.title;
}
static CGFloat bounded(CGFloat value, CGFloat low, CGFloat high) {
    return MAX(low, MIN(value,high));
}

@implementation G3TouchPad {
    Key keys[20];
    const G3PadSkin *skin;
    // One entry per control and press state. Resizing replaces that entry.
    UIImage *keyArt[20][2];
    NSUInteger count;
    NSMutableSet<UITouch *> *contacts;
    __weak UITouch *sticks[2];
    CGPoint axes[2];
    G3StickPoint anchors[2];
    CGFloat landscapeScale;
    G3StickTravel stickTravel[2];
    NSMutableSet<UITouch *> *landscapeTouches;
    NSMapTable<UITouch *,NSNumber *> *rightButtonTaps;
    __weak UITouch *tapCandidate;
    int tapSide, lastTapSide;
    CGPoint tapOrigin, lastTapPoint;
    NSTimeInterval tapStarted, lastTapEnded;
    UIImpactFeedbackGenerator *feedback;
    BOOL landscape;
    CGRect layoutFrame;
    UIInterfaceOrientation layoutOrientation;
    uint32_t pressed;
    BOOL compact;
    enum { G3PadAuto, G3PadController, G3PadVirtual } inputMode;
    NSMutableDictionary *layouts;
    G3PadEditor *editor;
    CGFloat artworkOpacity;
    NSUInteger selection;
    __weak UITouch *dragTouch;
    CGPoint dragOffset;
    void (^editingDone)(void);
}

- (instancetype)initWithFrame:(CGRect)frame {
    if ((self=[super initWithFrame:frame])) {
        self.multipleTouchEnabled=YES;
        self.opaque=NO;
        self.contentMode=UIViewContentModeRedraw;
        layouts=[NSMutableDictionary dictionaryWithDictionary:[NSUserDefaults.standardUserDefaults dictionaryForKey:layoutKey]];
        _controlsHidden=[NSUserDefaults.standardUserDefaults boolForKey:@"G3PadHidden"];
        contacts=[NSMutableSet set];
        landscapeTouches=[NSMutableSet set];
        rightButtonTaps=[NSMapTable strongToStrongObjectsMapTable];
        feedback=[[UIImpactFeedbackGenerator alloc] initWithStyle:UIImpactFeedbackStyleLight];
        NSNotificationCenter *center=NSNotificationCenter.defaultCenter;
        skin=g3SavedSkin();
        [center addObserver:self selector:@selector(skinChanged:) name:G3PadSkinChanged object:nil];
        [center addObserver:self selector:@selector(controllerChanged:) name:@"G3PhysicalPadActive" object:nil];
        [center addObserver:self selector:@selector(physicalStickActive:) name:@"G3PhysicalStickActive" object:nil];
        [center addObserver:self selector:@selector(controllerChanged:) name:GCControllerDidDisconnectNotification object:nil];
        [self reset];
    }
    return self;
}

- (BOOL)controllerConnected {
    for (GCController *device in GCController.controllers) if (device.extendedGamepad) return YES;
    return NO;
}
- (BOOL)usingController { return inputMode==G3PadController || compact || _controlsHidden; }
- (void)useController:(BOOL)physical {
    if (!self.controllerConnected) return;
    inputMode=physical ? G3PadController : G3PadVirtual;
    if (physical) [self reset];
    else self.controlsHidden=NO;
}
- (void)controllerChanged:(NSNotification *)notice {
    // A keyboard or Simulator can advertise a controller with no gamepad in use.
    if ([notice.name isEqualToString:GCControllerDidDisconnectNotification])
        inputMode=G3PadAuto;
    if (editor || inputMode==G3PadVirtual) return;
    compact=[notice.name isEqualToString:@"G3PhysicalPadActive"];
    [self reset];
}

- (void)physicalStickActive:(NSNotification *)notice {
    if (landscape && !editor && inputMode!=G3PadVirtual) {
        compact=YES;
        [self reset];
    }
}

- (void)setHidden:(BOOL)hidden {
    if (hidden && !self.hidden) {
        if (editor) [self finishEditing:NO];
        [self reset];
    }
    [super setHidden:hidden];
}

- (void)setControlsHidden:(BOOL)hidden {
    _controlsHidden=hidden;
    [NSUserDefaults.standardUserDefaults setBool:hidden forKey:@"G3PadHidden"];
    compact=NO;
    [self reset];
}

- (BOOL)editingLayout { return editor!=nil; }
- (void)skinChanged:(NSNotification *)notification {
    if (!editor) [self displaySkin:g3SavedSkin()];
}
- (void)displaySkin:(const G3PadSkin *)choice {
    if (skin!=choice) {
        skin=choice;
        [self clearKeyArt];
        [self setNeedsDisplay];
    }
    if (editor) {
        __weak G3TouchPad *owner=self;
        g3SkinPicker(editor.skinPicker,skin,^(const G3PadSkin *option){ [owner displaySkin:option]; });
    }
}
- (void)clearKeyArt {
    for (NSUInteger i=0;i<sizeof(keyArt)/sizeof(*keyArt);i++) keyArt[i][0]=keyArt[i][1]=nil;
}
- (NSString *)layoutName { return landscape ? @"landscape" : @"portrait"; }
- (NSDictionary *)valuesForControl:(NSUInteger)index {
    NSString *name=controlID(keys[index],index);
    NSDictionary *preset=g3DefaultTouchLayout(landscape)[name];
    NSDictionary *custom=layouts[self.layoutName][name];
    if (!custom) return preset;
    NSMutableDictionary *values=[NSMutableDictionary dictionaryWithDictionary:preset];
    [values addEntriesFromDictionary:custom];
    return values;
}
- (CGFloat)globalOpacity {
    NSNumber *value=layouts[self.layoutName][G3PadGlobalOpacity] ?: g3DefaultTouchLayout(landscape)[G3PadGlobalOpacity];
    return value.doubleValue;
}

- (void)editLayoutWithCompletion:(void (^)(void))completion {
    [self layoutIfNeeded];
    if (editor || !count || self.hidden) return;
    [self reset];
    compact=NO;
    selection=5; // Cross
    editingDone=[completion copy];
    editor=[G3PadEditor new];
    __weak G3TouchPad *owner=self;
    editor.finish=^(BOOL save){ [owner finishEditing:save]; };
    editor.change=^(NSString *key, NSNumber *value){ [owner changeSelection:@{key:value}]; };
    editor.restore=^(BOOL all){ [owner restoreSelection:all]; };
    [self addSubview:editor];
    [self displaySkin:skin];
    [self refreshEditor];
    [self setNeedsLayout];
}
- (void)finishEditing:(BOOL)save {
    if (save) [NSUserDefaults.standardUserDefaults setObject:layouts forKey:layoutKey];
    else layouts=[NSMutableDictionary dictionaryWithDictionary:[NSUserDefaults.standardUserDefaults dictionaryForKey:layoutKey]];
    [editor removeFromSuperview];
    editor=nil;
    if (save) g3SaveSkin(skin);
    else [self displaySkin:g3SavedSkin()];
    [self reset];
    [self setNeedsLayout];
    [self layoutIfNeeded];
    editingDone();
    editingDone=nil;
}
- (void)selectControl:(NSUInteger)index {
    if (!editor || index>=count || (landscape && index==1)) return;
    selection=index;
    [self refreshEditor];
    [self setNeedsDisplay];
}
- (void)refreshEditor {
    NSMutableArray *items=[NSMutableArray array];
    __weak G3TouchPad *owner=self;
    for (NSUInteger i=0;i<count;i++) {
        if (landscape && i==1) continue; // Looking uses the entire right half, with no fixed control.
        UIAction *item=[UIAction actionWithTitle:controlName(keys[i],i)
             image:keys[i].hidden ? [UIImage systemImageNamed:@"eye.slash"] : nil identifier:nil
             handler:^(UIAction *action){ [owner selectControl:i]; }];
        if (i==selection) item.state=UIMenuElementStateOn;
        [items addObject:item];
    }
    NSDictionary *values=[self valuesForControl:selection];
    [editor showKey:controlName(keys[selection],selection)
               menu:[UIMenu menuWithTitle:landscape ? @"横屏按键" : @"竖屏按键" children:items]
             values:values globalOpacity:self.globalOpacity floating:landscape && selection==0];
}
- (void)changeSelection:(NSDictionary *)changes {
    NSMutableDictionary *layout=[NSMutableDictionary dictionaryWithDictionary:layouts[self.layoutName]];
    if (changes[G3PadGlobalOpacity]) {
        layout[G3PadGlobalOpacity]=changes[G3PadGlobalOpacity];
    } else {
        NSString *name=controlID(keys[selection],selection);
        NSMutableDictionary *values=[NSMutableDictionary dictionaryWithDictionary:layout[name]];
        [values addEntriesFromDictionary:changes];
        layout[name]=values;
    }
    layouts[self.layoutName]=layout;
    [self setNeedsLayout];
    [self layoutIfNeeded];
    if (changes[@"hidden"]) [self refreshEditor];
}
- (void)restoreSelection:(BOOL)all {
    NSMutableDictionary *layout=[NSMutableDictionary dictionaryWithDictionary:layouts[self.layoutName]];
    if (all) [layout removeAllObjects];
    else [layout removeObjectForKey:controlID(keys[selection],selection)];
    layouts[self.layoutName]=layout;
    [self setNeedsLayout];
    [self layoutIfNeeded];
    [self refreshEditor];
}

- (void)reset {
    dragTouch=nil;
    [contacts removeAllObjects];
    [landscapeTouches removeAllObjects];
    [rightButtonTaps removeAllObjects];
    tapCandidate=nil;
    lastTapEnded=0;
    g3_clear_pad_taps(UINT32_MAX);
    g3_clear_pad_swipe();
    sticks[0]=sticks[1]=nil;
    axes[0]=axes[1]=CGPointZero;
    pressed=0;
    g3_set_pad(0,128,128,128,128);
    [self setNeedsDisplay];
}

static CGFloat padScale(CGFloat width,CGFloat height,BOOL portrait) {
    CGFloat area=portrait ? g3PortraitPadHeight(height) : height;
    return MIN(1.24, MIN(area/320,width/(portrait ? 370 : 645)));
}

- (CGRect)performanceHUDFrameWithWidth:(CGFloat)width height:(CGFloat)height {
    CGRect safe=self.frame;
    CGFloat w=safe.size.width, h=safe.size.height;
    if (w<=16 || h<height+6) return CGRectZero;
    if (self.usingController) return CGRectMake(safe.origin.x+8,safe.origin.y+6,MIN(width,w-16),height);
    [self layoutIfNeeded];
    // A tall HUD reaches the right arrow below L2. Use the visible keys'
    // edited positions and radii, and keep short FPS labels above the D-pad.
    CGFloat top=6, left=8, right=w-8;
    for (NSUInteger i=2;i<count;++i) {
        Key k=keys[i];
        if (k.hidden || k.center.y-k.radius>top+height) continue;
        if (k.center.x<w/3) left=MAX(left,k.center.x+k.radius+5);
        else right=MIN(right,k.center.x-k.radius-5);
    }
    if (right-left<width*.8) {
        // In a narrow window use the space below the centre keys.
        top=MIN(51*padScale(w,h,NO)+6,h-height);
        left=w*.25; right=w*.75;
    }
    CGFloat fitted=MIN(width,right-left);
    return CGRectMake(safe.origin.x+(left+right-fitted)*.5,safe.origin.y+top,fitted,height);
}

- (void)layoutSubviews {
    [super layoutSubviews];
    UIInterfaceOrientation orientation=self.window.windowScene.effectiveGeometry.interfaceOrientation;
    BOOL geometryChanged=!CGRectEqualToRect(layoutFrame,self.frame) || layoutOrientation!=orientation;
    layoutOrientation=orientation;
    layoutFrame=self.frame;
    CGFloat w=self.bounds.size.width, h=self.bounds.size.height;
    BOOL portrait=h>w;
    BOOL wasLandscape=landscape;
    landscape=!portrait;
    if (landscape!=wasLandscape) [self clearKeyArt]; // L3/R3 share a slot in landscape.
    // Use the view compositor during play. At very low opacity UIKit stops
    // hit-testing the view, and in the editor the inspector must stay visible.
    CGFloat opacity=self.globalOpacity;
    BOOL artworkOnly=editor || opacity<=.01;
    self.alpha=artworkOnly ? 1 : opacity;
    artworkOpacity=artworkOnly ? opacity : 1;
    if (geometryChanged || (portrait && !editor)) [self reset];
    CGFloat area=portrait ? g3PortraitPadHeight(h) : h;
    CGFloat s=padScale(w,h,portrait);
    landscapeScale=s;
    BOOL phone=self.traitCollection.userInterfaceIdiom==UIUserInterfaceIdiomPhone;
    CGFloat top=h-area+28*s, row=h-92*s, side=32*s;
    CGFloat x=w-97*s, y=row-8*s, gap=53*s;
    CGFloat left=88*s;
    count=0;
#define STICK(X,Y,R) keys[count++]=(Key){{(X),(Y)},(R)*s,0,@""}
#define KEY(X,Y,M,T) keys[count++]=(Key){{(X),(Y)},G3PadButtonRadius*s,M,@T}
    STICK(left,row,60);
    STICK(portrait ? w*0.5 : x-151*s,portrait ? h-42*s : h-65*s,portrait ? 35 : 46);
    KEY(x+gap,y,BTN_CIRCLE,"○");
    KEY(x-gap,y,BTN_SQUARE,"□");
    KEY(x,y-gap,BTN_TRIANGLE,"△");
    KEY(x,y+gap,BTN_CROSS,"×");
    KEY(side,top,BTN_L1,"L1");
    KEY(side+56*s,top,BTN_L2,"L2");
    KEY(w-side,top,BTN_R1,"R1");
    KEY(w-side-56*s,top,BTN_R2,"R2");
    KEY(w*0.5+27*s,top,BTN_OPTIONS,"☰");
    // Leave room below L2 and between the equally sized direction buttons.
    KEY(left,top+56*s,BTN_UP,"↑");
    KEY(left,top+114*s,BTN_DOWN,"↓");
    KEY(left-45*s,top+85*s,BTN_LEFT,"←");
    KEY(left+45*s,top+85*s,BTN_RIGHT,"→");
    if (portrait) {
        KEY(left+100*s,top+88*s,BTN_L3,"L3");
        KEY(w-left-33*s,top+88*s,BTN_R3,"R3");
    } else {
        KEY(w*0.5,h-42*s,BTN_L3|BTN_R3,"L3+R3");
    }
#undef KEY
#undef STICK
    for (NSUInteger i=0;i<count;i++) {
        Key *k=&keys[i];
        NSDictionary *values=[self valuesForControl:i];
        k->scale=[values[@"size"] ?: @1 doubleValue];
        k->opacity=[values[@"opacity"] ?: @1 doubleValue];
        k->hidden=[values[@"hidden"] boolValue];
        k->hitRadius=(k->radius+(i<2 ? 5 : 7))*[values[@"hit"] ?: @1 doubleValue];
        k->radius=landscape && i==G3TouchLeft ? g3_touch_left_radius(k->scale) : k->radius*k->scale;
        if (values[@"x"]) k->center=CGPointMake([values[@"x"] doubleValue]*w,[values[@"y"] doubleValue]*h);
        if (values) {
            CGFloat r=MIN(k->radius,MIN(w,h)/2);
            k->center.x=bounded(k->center.x,r,landscape && !i ? w/2 : w-r);
            k->center.y=bounded(k->center.y,r,h-r);
        }
    }
    // Phone movement follows the edited ring. The tablet uses a fixed base
    // with its existing layout-scaled response.
    stickTravel[G3TouchLeft]=g3_touch_travel(false,phone,phone ? keys[G3TouchLeft].scale : s);
    stickTravel[G3TouchRight]=g3_touch_travel(true,phone,s);
    if (editor) {
        if (landscape!=wasLandscape) { selection=5; [self refreshEditor]; }
        [editor placeIn:self.bounds.size];
    }
    [self setNeedsDisplay];
}

// Keep the artwork in the safe area, but split input at the screen midpoint.
- (CGRect)playBounds {
    UIView *parent=self.superview;
    if (!landscape || !stickTravel[G3TouchRight].phone || !parent) return self.bounds;
    return [self convertRect:parent.bounds fromView:parent];
}
- (BOOL)pointInside:(CGPoint)p withEvent:(UIEvent *)event {
    if ([super pointInside:p withEvent:event]) return YES;
    if (editor || _controlsHidden || inputMode==G3PadController) return NO;
    CGRect area=self.playBounds;
    return p.x>=CGRectGetMidX(area) && CGRectContainsPoint(area,p);
}

- (uint32_t)buttonAt:(CGPoint)p {
    CGFloat best=CGFLOAT_MAX;
    uint32_t bit=0;
    for (unsigned i=2;i<count;++i) {
        Key k=keys[i];
        CGFloat d=hypot(p.x-k.center.x,p.y-k.center.y);
        if (!k.hidden && d<=k.hitRadius && d<best) { best=d; bit=k.button; }
    }
    return bit;
}

- (BOOL)tapPointAllowed:(CGPoint)p side:(int)side {
    CGRect area=self.playBounds;
    if (!CGRectContainsPoint(self.bounds,p) ||
        g3_touch_lane(p.x-CGRectGetMinX(area),area.size.width,[self buttonAt:p]!=0,NO,NO)!=side) return NO;
    if (side==G3TouchRight) {
        for (unsigned i=2;i<count;++i) {
            Key k=keys[i];
            if (!k.hidden && g3_touch_near_button(hypot(p.x-k.center.x,p.y-k.center.y),k.radius)) return NO;
        }
    }
    return YES;
}
- (void)invalidateTap {
    tapCandidate=nil;
    lastTapEnded=0;
}
- (void)emitButtonFeedback {
    CGFloat intensity=g3ButtonFeedbackIntensity();
    if (intensity==0) return;
    [feedback impactOccurredWithIntensity:intensity];
    [feedback prepare];
}
- (void)updateTapForTouches:(NSSet<UITouch *> *)touches {
    UITouch *touch=tapCandidate;
    if (!touch || ![touches containsObject:touch]) return;
    CGPoint p=[touch locationInView:self];
    CGFloat drift=hypot(p.x-tapOrigin.x,p.y-tapOrigin.y);
    CGFloat maxDrift=stickTravel[tapSide].dead;
    if (!g3_touch_short_tap(touch.timestamp-tapStarted,drift,maxDrift) ||
        ![self tapPointAllowed:p side:tapSide]) [self invalidateTap];
}
- (void)trackSwipe:(NSSet<UITouch *> *)touches event:(UIEvent *)event {
    // Only the finger assigned to the stick at touch-down can drive a swipe.
    UITouch *right=sticks[G3TouchRight];
    G3StickTravel travel=stickTravel[G3TouchRight];
    if (!travel.phone || !right || ![touches containsObject:right]) return;
    // Inspect one center even when the peak and return arrive together.
    NSArray<UITouch *> *samples=[event coalescedTouchesForTouch:right];
    if (!samples.count) samples=@[right];
    for (UITouch *sample in samples.reverseObjectEnumerator) {
        CGPoint location=[sample locationInView:self];
        G3StickPoint origin=anchors[G3TouchRight];
        G3StickPoint out=g3_touch_stick(&origin,(G3StickPoint){location.x,location.y},travel);
        if (!out.x && !out.y) continue;
        [self invalidateTap];
        g3_queue_pad_swipe(g3_touch_axis(out.x),g3_touch_axis(out.y));
        return;
    }
}
- (void)updatePadForTouches:(NSSet<UITouch *> *)touches {
    if (count<2) return;
    uint8_t values[4]={128,128,128,128};
    uint32_t previousPressed=pressed;
    pressed=0;
    for (unsigned i=0;i<2;i++) {
        if (!sticks[i]) { axes[i]=CGPointZero; continue; }
        CGPoint p=[sticks[i] locationInView:self];
        if (landscape) {
            G3StickPoint out=g3_touch_stick(&anchors[i],(G3StickPoint){p.x,p.y},
                                           stickTravel[i]);
            // Returning to center while still touching re-arms the stick.
            if (i==G3TouchRight && !out.x && !out.y && (axes[i].x || axes[i].y))
                g3_clear_pad_swipe();
            axes[i]=CGPointMake(out.x,out.y);
            values[i*2]=g3_touch_axis(out.x);
            values[i*2+1]=g3_touch_axis(out.y);
            continue;
        }
        CGFloat x=p.x-keys[i].center.x, y=p.y-keys[i].center.y;
        CGFloat length=MAX(hypot(x,y),keys[i].radius*0.65);
        axes[i]=CGPointMake(x/length,y/length);
        values[i*2]=lrint((axes[i].x+1)*127.5);
        values[i*2+1]=lrint((axes[i].y+1)*127.5);
    }
    for (UITouch *touch in contacts) {
        if (touch==sticks[0] || touch==sticks[1]) continue;
        pressed|=[self buttonAt:[touch locationInView:self]];
    }
    g3_set_pad(pressed,values[0],values[1],values[2],values[3]);
    if (landscape && (pressed & ~previousPressed)) [self emitButtonFeedback];
    // The floating right stick has no artwork. A swipe shouldn't redraw the
    // whole overlay, even while the other thumb is holding the left stick.
    if (!landscape || pressed!=previousPressed || (sticks[0] && [touches containsObject:sticks[0]]))
        [self setNeedsDisplay];
}

- (void)touchesBegan:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event {
    if (editor) {
        if (dragTouch) return;
        UITouch *touch=touches.anyObject;
        CGPoint p=[touch locationInView:self];
        CGFloat closest=CGFLOAT_MAX;
        for (NSUInteger i=0;i<count;i++) {
            if ((landscape && i==1) || (keys[i].hidden && i!=selection)) continue;
            CGFloat d=hypot(p.x-keys[i].center.x,p.y-keys[i].center.y);
            if (d<=MAX(22,keys[i].radius)+5 && d<closest) {
                closest=d;
                selection=i;
            }
        }
        if (closest<CGFLOAT_MAX) {
            dragTouch=touch;
            dragOffset=CGPointMake(keys[selection].center.x-p.x,keys[selection].center.y-p.y);
            [self selectControl:selection];
        }
        return;
    }
    if (_controlsHidden || inputMode==G3PadController) return;
    if (compact) [self setNeedsDisplay];
    compact=NO;
    BOOL solo=landscape && landscapeTouches.count==0 && touches.count==1;
    if (landscape && !solo) [self invalidateTap];
    if (landscape) [landscapeTouches unionSet:touches];
    CGRect area=self.playBounds;
    for (UITouch *touch in touches) {
        CGPoint p=[touch locationInView:self];
        if (landscape) {
            if (![self pointInside:p withEvent:event]) continue;
            uint32_t button=CGRectContainsPoint(self.bounds,p) ? [self buttonAt:p] : 0;
            int lane=g3_touch_lane(p.x-CGRectGetMinX(area),area.size.width,button!=0,
                                  sticks[0]!=nil,sticks[1]!=nil);
            if (lane==G3TouchButton) {
                [contacts addObject:touch];
                if (stickTravel[G3TouchRight].phone && p.x>=CGRectGetMidX(area)) {
                    if (!sticks[G3TouchRight]) g3_clear_pad_swipe();
                    // A quick press can begin and end between two game reads.
                    [rightButtonTaps setObject:@(button) forKey:touch];
                    g3_queue_pad_tap(button);
                }
                [self invalidateTap];
            }
            else if (lane==G3TouchLeft || lane==G3TouchRight) {
                if (lane==G3TouchRight) g3_clear_pad_swipe();
                sticks[lane]=touch;
                anchors[lane]=(G3StickPoint){p.x,p.y};
                if (solo && [self tapPointAllowed:p side:lane]) {
                    if (lastTapEnded && (lastTapSide!=lane ||
                        !g3_touch_double(touch.timestamp-lastTapEnded,
                                         hypot(p.x-lastTapPoint.x,p.y-lastTapPoint.y),landscapeScale)))
                        [self invalidateTap];
                    tapCandidate=touch;
                    tapStarted=touch.timestamp;
                    tapOrigin=p;
                    tapSide=lane;
                } else [self invalidateTap];
            }
            continue;
        }
        [contacts addObject:touch];
        for (unsigned i=0;i<2;i++) {
            Key k=keys[i];
            if (!k.hidden && !sticks[i] && hypot(p.x-k.center.x,p.y-k.center.y)<=k.hitRadius) {
                sticks[i]=touch;
                break;
            }
        }
    }
    [self updatePadForTouches:touches];
}
- (void)touchesMoved:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event {
    if (editor) {
        if (dragTouch && [touches containsObject:dragTouch]) {
            CGPoint p=[dragTouch locationInView:self];
            CGSize size=self.bounds.size;
            [self changeSelection:@{@"x":@(bounded((p.x+dragOffset.x)/size.width,0,landscape && !selection ? .5 : 1)),
                                    @"y":@(bounded((p.y+dragOffset.y)/size.height,0,1))}];
        }
        return;
    }
    if (_controlsHidden || inputMode==G3PadController) return;
    if (landscape) {
        [self trackSwipe:touches event:event];
        [self updateTapForTouches:touches];
    }
    [self updatePadForTouches:touches];
}
- (void)finishTouches:(NSSet<UITouch *> *)touches event:(UIEvent *)event cancelled:(BOOL)cancelled {
    if (editor || _controlsHidden || inputMode==G3PadController) {
        if (dragTouch && [touches containsObject:dragTouch]) dragTouch=nil;
        return;
    }
    if (landscape) {
        if (cancelled) {
            [self invalidateTap];
            if (sticks[G3TouchRight] && [touches containsObject:sticks[G3TouchRight]]) g3_clear_pad_swipe();
        } else {
            [self trackSwipe:touches event:event];
            [self updateTapForTouches:touches];
        }
        for (UITouch *button in touches) {
            NSNumber *tap=[rightButtonTaps objectForKey:button];
            if (!tap) continue;
            if (cancelled) g3_clear_pad_taps(tap.unsignedIntValue);
            [rightButtonTaps removeObjectForKey:button];
        }
        UITouch *touch=tapCandidate;
        if (touch && [touches containsObject:touch]) {
            if (lastTapEnded) {
                g3_queue_pad_tap(tapSide==G3TouchLeft ? BTN_L3 : BTN_R3);
                [self emitButtonFeedback];
                lastTapEnded=0;
            } else {
                lastTapEnded=touch.timestamp;
                lastTapSide=tapSide;
                lastTapPoint=tapOrigin;
            }
            tapCandidate=nil;
        }
        [landscapeTouches minusSet:touches];
    }
    for (unsigned i=0;i<2;i++) if (sticks[i] && [touches containsObject:sticks[i]]) {
        if (i==G3TouchLeft) [self setNeedsDisplay];
        sticks[i]=nil;
    }
    [contacts minusSet:touches];
    [self updatePadForTouches:touches];
}
- (void)touchesEnded:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event {
    [self finishTouches:touches event:event cancelled:NO];
}
- (void)touchesCancelled:(NSSet<UITouch *> *)touches withEvent:(UIEvent *)event {
    [self finishTouches:touches event:event cancelled:YES];
}

- (void)drawRect:(CGRect)rect {
    if (!editor && (self.usingController || artworkOpacity==0)) return;
    CGContextRef context=UIGraphicsGetCurrentContext();
    if (editor) {
        [[UIColor colorWithWhite:0 alpha:.38] setFill];
        UIRectFill(rect);
    }
    // Fade the finished controls as a group. Keep the backdrop and selection
    // guides outside the group, including when the slider is at zero.
    if (artworkOpacity<1) {
        CGContextSaveGState(context);
        CGContextSetAlpha(context,artworkOpacity);
        CGContextBeginTransparencyLayer(context,NULL);
    }
    if (landscape && count>=2 && (!keys[0].hidden || (editor && !selection))) {
        CGContextSaveGState(context);
        CGContextSetAlpha(context,keys[0].opacity);
        // TouchNX BOTW main 390c2b35: DmGamepad.m / botw_touch_layout.h.
        // Default BOTW layout unit is 1 and movement size is 123.2/154.
        const CGFloat radius=keys[0].radius, unit=.8*keys[0].scale, lineWidth=1.8;
        UITouch *left=sticks[0];
        CGPoint home=keys[0].center;
        CGPoint h=left ? CGPointMake(anchors[0].x,anchors[0].y) : home;
        if (left || editor) {
            UIBezierPath *ring=[UIBezierPath bezierPathWithOvalInRect:CGRectMake(h.x-radius,h.y-radius,2*radius,2*radius)];
            [[UIColor colorWithWhite:.78 alpha:editor ? .55 : .10] setStroke];
            ring.lineWidth=lineWidth;
            [ring stroke];
        }
        CGFloat k=30*unit;
        UIColor *faint=[UIColor colorWithWhite:1 alpha:editor ? .7 : .15];
        UIBezierPath *knob=[UIBezierPath bezierPathWithOvalInRect:CGRectMake(h.x-k,h.y-k,2*k,2*k)];
        [faint setStroke];
        knob.lineWidth=1.5;
        [knob stroke];
        CGPathRef arrows=dm_pad_four_arrows_path(h,17*unit,12*unit);
        [faint setFill];
        [[UIBezierPath bezierPathWithCGPath:arrows] fill];
        CGPathRelease(arrows);
        if (left) {
            CGPathRef direction=dm_pad_stick_direction_path(h,[left locationInView:self],radius,unit,lineWidth);
            if (direction) {
                [[UIColor colorWithRed:226/255.0 green:222/255.0 blue:211/255.0 alpha:.15] setFill];
                [[UIBezierPath bezierPathWithCGPath:direction] fill];
                CGPathRelease(direction);
            }
        }
        CGContextRestoreGState(context);
    }
    for (unsigned i=landscape ? 2 : 0;i<count;i++) {
        Key k=keys[i];
        if (k.hidden && !(editor && selection==i)) continue;
        CGContextSaveGState(context);
        CGContextSetAlpha(context,k.opacity);
        CGPoint p=k.center;
        CGFloat r=k.radius;
        BOOL down=k.button && (pressed & k.button)==k.button;
        CGRect bounds=CGRectMake(p.x-r,p.y-r,r*2,r*2);
        if (i>=2 && skin->frame!=G3Classic) {
            CGFloat scale=self.contentScaleFactor;
            CGFloat diameter=ceil(2*r*scale)/scale;
            UIImage *art=keyArt[i][down];
            if (!art || art.size.width!=diameter || art.scale!=scale) {
                art=g3PadImage(skin,k.button,k.title,diameter,scale,down);
                keyArt[i][down]=art;
            }
            [art drawInRect:bounds];
            CGContextRestoreGState(context);
            continue;
        }
        UIBezierPath *circle=[UIBezierPath bezierPathWithOvalInRect:bounds];
        [(down ? [UIColor colorWithRed:0.80 green:0.32 blue:0.13 alpha:0.8] :
                   [UIColor colorWithWhite:0.02 alpha:0.32]) setFill];
        [circle fill];
        [[UIColor colorWithWhite:1 alpha:0.55] setStroke];
        circle.lineWidth=1.2;
        [circle stroke];
        if (i<2) {
            CGFloat x=p.x+r*axes[i].x*0.55, y=p.y+r*axes[i].y*0.55;
            [[UIColor colorWithWhite:1 alpha:0.45] setFill];
            [[UIBezierPath bezierPathWithOvalInRect:CGRectMake(x-r*0.4,y-r*0.4,r*0.8,r*0.8)] fill];
        } else {
            CGFloat fontScale=k.button==(BTN_L3|BTN_R3) ? .48 : (i<6 ? 1.23 : .74);
            NSDictionary *attrs=@{NSFontAttributeName:[UIFont systemFontOfSize:r*fontScale
                                                                        weight:UIFontWeightSemibold],
                                   NSForegroundColorAttributeName:[UIColor colorWithWhite:1 alpha:0.9]};
            CGSize size=[k.title sizeWithAttributes:attrs];
            [k.title drawAtPoint:CGPointMake(p.x-size.width*0.5,p.y-size.height*0.5) withAttributes:attrs];
        }
        CGContextRestoreGState(context);
    }
    if (artworkOpacity<1) {
        CGContextEndTransparencyLayer(context);
        CGContextRestoreGState(context);
    }
    if (editor) {
        Key k=keys[selection];
        CGPoint c=k.center;
        CGFloat r=k.radius;
        [[UIColor colorWithRed:1 green:.78 blue:.4 alpha:1] setStroke];
        UIBezierPath *ring=[UIBezierPath bezierPathWithOvalInRect:CGRectMake(c.x-r,c.y-r,2*r,2*r)];
        ring.lineWidth=2;
        [ring stroke];
        if (!landscape || selection) {
            CGFloat hit=k.hitRadius;
            UIBezierPath *zone=[UIBezierPath bezierPathWithOvalInRect:CGRectMake(c.x-hit,c.y-hit,2*hit,2*hit)];
            [zone setLineDash:(CGFloat[]){4,3} count:2 phase:0];
            [zone stroke];
        }
    }
}
@end
