// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "PadSkin.h"
#include "../../src/runtime_pad_types.h"

// All paths use a 100-unit artboard. Render directly at the requested screen
// scale, without shipping bitmaps, a font, or an SVG parser.
static void g3PadGlyph(CGContextRef c,G3PadGlyph glyph) {
    CGContextSaveGState(c);
    CGContextSetLineJoin(c,kCGLineJoinRound);
    CGContextSetLineCap(c,kCGLineCapRound);
#define M(x,y) CGContextMoveToPoint(c,x,y)
#define L(x,y) CGContextAddLineToPoint(c,x,y)
#define Q(x,y,u,v) CGContextAddQuadCurveToPoint(c,x,y,u,v)
#define Z() CGContextClosePath(c)
#define STROKE(w) do { CGContextSetLineWidth(c,w); CGContextStrokePath(c); } while (0)
    CGFloat angle=glyph==G3Hammer ? 38 : glyph==G3Fist ? 16 : glyph==G3Palm ? 22 : 0;
    if (angle) {
        CGContextTranslateCTM(c,50,50);
        CGContextRotateCTM(c,angle*M_PI/180);
        CGContextTranslateCTM(c,-50,-50);
    }
    switch (glyph) {
        case G3Sword:
            M(35,52); L(72,15); L(94,7); L(86,29); L(49,66); L(44,61); L(81,20); L(40,57); Z();
            M(15,45); L(29,50); L(50,71); L(55,86); L(30,67); L(13,90); L(7,91); L(5,85); L(29,66); Z();
            break;
        case G3Swords:
            for (int i=0;i<2;i++) {
                M(5,4); L(23,11); L(70,59); L(60,69); L(12,21); Z();
                M(50,82); L(51,73); L(73,51); L(82,50); L(69,66); L(91,85); L(92,92); L(85,91); L(66,69); Z();
                CGContextFillPath(c);
                CGContextTranslateCTM(c,100,0); CGContextScaleCTM(c,-1,1);
            }
            break;
        case G3Blade:
            M(11,77); L(28,60); L(23,51); L(12,43); L(34,46); L(51,31); L(45,28); L(67,22);
            L(59,19); Q(82,18,94,4); Q(92,40,57,63); L(70,61); L(49,73); L(51,89); L(37,69);
            L(20,87); L(12,89); Z();
            M(38,52); L(45,59); Q(71,42,83,20); Q(63,42,38,52); Z();
            break;
        case G3Hammer:
            CGContextAddRect(c,CGRectMake(22,12,56,32));
            M(11,10); L(19,10); L(19,46); L(11,46); L(6,28); Z();
            M(81,10); L(89,10); L(94,28); L(89,46); L(81,46); Z();
            M(43,48); L(57,48); L(55,88); L(45,88); Z();
            CGContextAddRect(c,CGRectMake(42,91,16,7));
            M(36,29); L(50,39); L(64,29); L(50,17); Z();
            break;
        case G3Claws:
            M(7,60); Q(10,22,64,10); L(36,30); L(42,33); Z();
            M(20,80); Q(28,31,92,14); L(61,37); L(67,42); Z();
            M(47,92); Q(48,63,93,38); L(76,60); L(81,65); Z();
            break;
        case G3Impact:
            M(45,5); L(57,5); L(57,43); L(70,36); L(51,68); L(31,36); L(45,43); Z();
            for (int i=0;i<2;i++) {
                M(22,20); L(30,39); L(22,35); Z();
                M(5,43); L(35,64); L(29,50); L(46,70); L(33,71); L(9,62); L(27,64); Z();
                M(49,75); L(30,91); L(36,79); L(14,82); Z();
                CGContextTranslateCTM(c,100,0); CGContextScaleCTM(c,-1,1);
            }
            break;
        case G3Jump:
            CGContextFillEllipseInRect(c,CGRectMake(46,4,18,18));
            M(42,48); L(52,30); L(70,28); L(80,8); M(50,30); L(30,25); L(18,40);
            M(43,48); L(63,46); L(75,63); M(43,48); L(31,71); L(11,76); STROKE(9);
            M(42,48); L(52,30); STROKE(16);
            M(45,92); L(58,59); L(60,78); Z(); M(65,92); L(69,73); L(74,78); Z();
            break;
        case G3Wings:
            for (int i=0;i<2;i++) {
                M(46,43); CGContextAddCurveToPoint(c,34,28,26,38,1,12); Q(6,43,37,48); Q(18,46,8,39);
                Q(15,57,38,57); L(17,55); Q(22,69,40,66); L(29,70); Q(34,77,42,75); Z();
                CGContextTranslateCTM(c,100,0); CGContextScaleCTM(c,-1,1);
            }
            M(50,31); L(57,52); L(50,86); L(43,52); Z();
            break;
        case G3Fist:
            for (int i=0;i<4;i++) {
                CGFloat y=(CGFloat[]){22,12,14,23}[i], h=(CGFloat[]){28,30,28,25}[i];
                CGPathRef finger=CGPathCreateWithRoundedRect(CGRectMake(14+18*i,y,15,h),6,6,NULL);
                CGContextAddPath(c,finger);
                CGPathRelease(finger);
            }
            M(17,54); Q(26,59,32,50); Q(32,60,39,63); L(55,63); L(46,74); L(55,77); L(65,59);
            L(44,59); Q(35,59,36,49); L(76,48); Q(88,48,85,60); L(74,75); L(71,91); L(32,91);
            L(31,81); Q(17,72,17,54); Z();
            break;
        case G3Palm:
            M(31,91); L(29,81); Q(20,65,6,53); Q(3,42,14,46); L(28,56); L(24,21); Q(25,12,34,17);
            L(40,45); L(38,9); Q(43,0,49,9); L(53,44); L(55,13); Q(59,4,66,13); L(66,47);
            L(73,26); Q(80,18,84,28); L(82,62); Q(82,74,72,84); L(72,91); Z();
            break;
        case G3Tap:
            CGContextAddArc(c,49,25,20,.78*M_PI,2.22*M_PI,0); STROKE(5);
            M(37,95); L(9,61); Q(10,52,20,55); L(42,70); L(42,24); Q(49,13,56,24);
            L(56,49); L(65,45); L(77,49); L(89,56); L(83,95); Z();
            break;
        case G3Shield:
            M(50,4); Q(70,15,89,17); Q(91,69,50,96); Q(9,69,11,17); Q(31,15,50,4); Z();
            M(50,15); L(21,25); Q(25,66,50,82); Q(75,66,79,25); Z();
            M(50,22); L(50,74); Q(31,55,28,30); Z();
            break;
        case G3Bow:
            M(8,16); Q(26,29,30,58); Q(31,68,42,69); Q(72,74,85,92); M(10,14); L(86,90); STROKE(5);
            M(13,81); L(74,20); L(67,18); L(95,5); L(82,33); L(80,26); L(19,87); L(17,95);
            L(4,96); L(5,84); Z();
            break;
        case G3Fire:
            M(48,91); Q(13,87,13,58); Q(13,43,25,29); Q(23,48,35,49); Q(25,26,55,3);
            Q(49,24,70,40); L(76,26); Q(102,80,57,91); Q(77,71,56,51); L(55,64);
            L(44,57); Q(32,76,48,91); Z();
            break;
        case G3Helmet:
            M(15,48); Q(9,7,50,7); Q(91,7,85,48); L(79,41); L(72,40); L(53,48); L(53,75);
            L(47,75); L(47,48); L(28,40); L(21,41); Z();
            M(21,49); L(39,58); L(39,93); L(16,78); L(23,68); Z();
            M(79,49); L(61,58); L(61,93); L(84,78); L(77,68); Z();
            break;
        case G3Whip:
            M(7,87); L(32,62); Q(67,84,80,56); CGContextAddCurveToPoint(c,101,11,32,0,26,29);
            CGContextAddCurveToPoint(c,20,55,71,55,63,31); STROKE(8);
            M(48,38); L(69,43); L(65,21); Z();
            break;
    }
    CGContextEOFillPath(c);
    CGContextRestoreGState(c);
#undef M
#undef L
#undef Q
#undef Z
#undef STROKE
}

static UIColor *g3PadColor(uint32_t rgb,CGFloat alpha) {
    return [UIColor colorWithRed:(rgb>>16)/255.0 green:((rgb>>8)&255)/255.0 blue:(rgb&255)/255.0 alpha:alpha];
}
static void g3PadBorder(CGContextRef c,G3PadFrame frame,BOOL main,BOOL down) {
    CGContextSaveGState(c);
    if (down) {
        [g3PadColor(0x231915,.38) setFill];
        CGContextFillEllipseInRect(c,CGRectMake(-48,-48,96,96));
    }
    if (frame==G3Ink) {
        CGContextRotateCTM(c,-21*M_PI/180);
        const CGPoint brush[]={{-51,-9},{-6,-18},{-19,-19},{46,-23},{32,-17},{51,-17},{36,-10},{41,-10},
            {32,-3},{49,-3},{26,5},{36,5},{3,14},{16,14},{-45,22},{-32,15},{-47,17},{-38,10},
            {-55,10},{-26,0},{-43,0},{-32,-7}};
        [g3PadColor(main ? 0x89170e : 0x141112,main ? .21 : .13) setFill];
        CGContextAddLines(c,brush,sizeof(brush)/sizeof(*brush));
        CGContextFillPath(c);
        if (main) {
            const CGPoint marks[]={{-47,22},{34,8},{-35,-14},{41,-30}};
            [g3PadColor(0xff582e,.46) setStroke];
            CGContextSetLineWidth(c,2);
            CGContextStrokeLineSegments(c,marks,4);
        }
    } else {
        BOOL bronze=frame==G3Bronze;
        CGRect rim=CGRectMake(-48,-48,96,96);
        [g3PadColor(bronze && main ? 0x782213 : 0x0c1014,bronze ? (main ? .19 : .13) : (main ? .14 : .095)) setFill];
        CGContextFillEllipseInRect(c,rim);
        [g3PadColor(bronze ? 0xffdfa4 : 0xffffff,main ? .59 : bronze ? .48 : .35) setStroke];
        CGContextSetLineWidth(c,main ? 2 : 1.5);
        CGContextStrokeEllipseInRect(c,rim);
        if (bronze) {
            [g3PadColor(0xffe8b3,.75) setFill];
            const CGPoint jewel[]={{-3,-46},{0,-50},{3,-46},{0,-42}};
            for (int i=0;i<4;i++) {
                CGContextAddLines(c,jewel,4);
                CGContextFillPath(c);
                if (main && !(i%2)) {
                    CGContextAddArc(c,0,0,43,1.28*M_PI,1.72*M_PI,0);
                    CGContextStrokePath(c);
                }
                CGContextRotateCTM(c,M_PI_2);
            }
        }
    }
    CGContextRestoreGState(c);
}
static UIImage *g3PadImage(const G3PadSkin *skin,uint32_t button,NSString *title,CGFloat diameter,CGFloat scale,BOOL down) {
    UIGraphicsImageRendererFormat *format=[UIGraphicsImageRendererFormat preferredFormat];
    format.scale=scale;
    format.opaque=NO;
    format.preferredRange=UIGraphicsImageRendererFormatRangeStandard;
    UIGraphicsImageRenderer *renderer=[[UIGraphicsImageRenderer alloc] initWithSize:CGSizeMake(diameter,diameter) format:format];
    return [renderer imageWithActions:^(UIGraphicsImageRendererContext *rendererContext) {
        CGContextRef c=rendererContext.CGContext;
        CGContextTranslateCTM(c,diameter/2,diameter/2);
        CGContextScaleCTM(c,diameter/100,diameter/100);
        BOOL rage=button==(BTN_L3|BTN_R3);
        g3PadBorder(c,skin->frame,button==BTN_SQUARE || rage,down);
        uint32_t rgb=skin->labelRGB;
        G3PadGlyph glyph=G3Helmet;
        BOOL icon=YES;
        CGFloat fontSize=23;
        switch (button) {
            case BTN_SQUARE: glyph=skin->light; if (skin->colorFaces) rgb=0xffa6db; fontSize=30; break;
            case BTN_TRIANGLE: glyph=skin->heavy; if (skin->colorFaces) rgb=0x8cffe0; fontSize=30; break;
            case BTN_CROSS: glyph=skin->jump; if (skin->colorFaces) rgb=0x8bd2ff; fontSize=34; break;
            case BTN_CIRCLE: glyph=G3Fist; if (skin->colorFaces) rgb=0xff9b8d; fontSize=30; break;
            case BTN_L1: glyph=G3Shield; break;
            case BTN_L2: glyph=G3Bow; break;
            case BTN_R1: glyph=skin->interact; break;
            case BTN_R2: glyph=G3Fire; break;
            case BTN_UP: glyph=G3Swords; fontSize=30; break;
            case BTN_DOWN: glyph=G3Fist; fontSize=30; break;
            case BTN_LEFT: glyph=G3Whip; fontSize=30; break;
            case BTN_RIGHT: glyph=G3Claws; fontSize=30; break;
            case BTN_L3|BTN_R3: fontSize=18; break;
            case BTN_L3: case BTN_R3: case BTN_OPTIONS:
                icon=NO; fontSize=36; break;
            default: NSCAssert(NO,@"Missing virtual key %u",button); return;
        }
        // Composite each silhouette once so overlapping strokes don't darken.
        // The layout's master opacity is applied to the finished control group.
        CGContextSetShadowWithColor(c,CGSizeMake(0,.5),1.5,UIColor.blackColor.CGColor);
        if (icon) {
            CGContextSaveGState(c);
            CGContextSetAlpha(c,down ? 1 : .65);
            CGContextBeginTransparencyLayer(c,NULL);
            [g3PadColor(skin->iconRGB,1) set];
            CGFloat w=glyph==G3Hammer ? 43 : glyph==G3Fist ? 46 : skin->frame==G3Ink ? 52 : 49;
            CGContextTranslateCTM(c,-w/2-(glyph==G3Hammer ? 4 : 0),-12-w/2);
            CGContextScaleCTM(c,w/100,w/100);
            g3PadGlyph(c,glyph);
            CGContextEndTransparencyLayer(c);
            CGContextRestoreGState(c);
        }
        CGContextSetAlpha(c,down ? 1 : .8125);
        NSDictionary *attrs=@{NSFontAttributeName:[UIFont systemFontOfSize:fontSize weight:UIFontWeightBold],
                               NSForegroundColorAttributeName:g3PadColor(rgb,1)};
        CGSize size=[title sizeWithAttributes:attrs];
        [title drawAtPoint:CGPointMake(-size.width/2,(icon ? 24 : 0)-size.height/2) withAttributes:attrs];
    }];
}
