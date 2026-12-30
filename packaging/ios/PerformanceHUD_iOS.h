// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>
#import <QuartzCore/QuartzCore.h>
#include <mach/mach.h>
#include <sys/resource.h>
#include "GameFPS.h"

// A single row at the top of the safe area, with monospaced metric digits.
// Scene and drawable metrics in GOW3 come from the native Metal 4 pipeline.
typedef struct {
    double cpu, memoryGiB;
    NSProcessInfoThermalState thermal;
} G3HUDSystemMetrics;

@interface G3HUDSystemSampler : NSObject
@property(nonatomic) BOOL queued; // owned by the UI thread; history below stays on the sampling queue
- (G3HUDSystemMetrics)read;
@end
@implementation G3HUDSystemSampler {
    double _cpuTime,_cpuWall;
}
- (G3HUDSystemMetrics)read {
    G3HUDSystemMetrics result={.cpu=-1,.memoryGiB=-1,.thermal=NSProcessInfo.processInfo.thermalState};
    task_vm_info_data_t vm={0};
    mach_msg_type_number_t count=TASK_VM_INFO_COUNT;
    if (task_info(mach_task_self(),TASK_VM_INFO,(task_info_t)&vm,&count)==KERN_SUCCESS &&
        count>=TASK_VM_INFO_REV1_COUNT) result.memoryGiB=vm.phys_footprint/1073741824.0;
    struct rusage usage;
    if (getrusage(RUSAGE_SELF,&usage)==0) {
        double now=CACurrentMediaTime();
        double used=usage.ru_utime.tv_sec+usage.ru_stime.tv_sec+(usage.ru_utime.tv_usec+usage.ru_stime.tv_usec)/1e6;
        // App CPU time as a share of all logical cores, as in TouchNX.
        if (_cpuWall>0 && now>_cpuWall && used>=_cpuTime) {
            NSUInteger cores=MAX(1,NSProcessInfo.processInfo.processorCount);
            result.cpu=fmin(100,100*(used-_cpuTime)/((now-_cpuWall)*cores));
        }
        _cpuTime=used; _cpuWall=now;
    } else _cpuTime=_cpuWall=0;
    return result;
}
@end

static inline NSString *g3HUDResolutionText(G3HUDFrame frame) {
    uint32_t scene=g3HudShortEdge(frame.size), output=g3HudShortEdge(frame.drawableSize);
    if (!scene || !output) return @"--";
    return [NSString stringWithFormat:@"%up➞%up",scene,output];
}
static inline NSString *g3HUDFPSValue(G3HUDFrame frame) {
    if (!frame.displayPrimary || !isfinite(frame.displayFPS) || frame.displayFPS<0) return @"--";
    if (frame.frameGen && frame.originalFPS>0 && frame.originalFPS<frame.displayFPS) {
        double base=round(frame.originalFPS), generated=round(frame.displayFPS-frame.originalFPS);
        return [NSString stringWithFormat:@"%.0f➞%.0f",base,base+generated];
    }
    return [NSString stringWithFormat:@"%.0f",frame.displayFPS];
}
static inline NSString *g3HUDFPSText(G3HUDFrame frame) {
    return [g3HUDFPSValue(frame) stringByAppendingString:@" FPS"];
}

// Trim transparent SF Symbol padding before fitting it to the thermal label.
static UIImage *g3HUDTightSymbol(UIImage *symbol) {
    UIGraphicsImageRenderer *renderer=[[UIGraphicsImageRenderer alloc] initWithSize:symbol.size];
    UIImage *raster=[renderer imageWithActions:^(UIGraphicsImageRendererContext *context) {
        (void)context;
        [symbol drawAtPoint:CGPointZero];
    }];
    size_t width=CGImageGetWidth(raster.CGImage),height=CGImageGetHeight(raster.CGImage);
    CGColorSpaceRef color=CGColorSpaceCreateDeviceRGB();
    CGContextRef bitmap=CGBitmapContextCreate(NULL,width,height,8,width*4,color,
        kCGImageAlphaPremultipliedLast|kCGBitmapByteOrder32Big);
    NSCAssert(bitmap,@"Unable to rasterize HUD symbol");
    CGContextDrawImage(bitmap,CGRectMake(0,0,width,height),raster.CGImage);
    const uint8_t *pixels=CGBitmapContextGetData(bitmap);
    size_t left=width,top=height,right=0,bottom=0;
    for (size_t y=0;y<height;y++) for (size_t x=0;x<width;x++) {
        if (!pixels[(y*width+x)*4+3]) continue;
        left=MIN(left,x); top=MIN(top,y); right=MAX(right,x+1); bottom=MAX(bottom,y+1);
    }
    NSCAssert(right>left && bottom>top,@"HUD symbol has no visible pixels");
    CGImageRef image=CGBitmapContextCreateImage(bitmap);
    CGImageRef crop=CGImageCreateWithImageInRect(image,CGRectMake(left,top,right-left,bottom-top));
    UIImage *result=[UIImage imageWithCGImage:crop scale:raster.scale orientation:UIImageOrientationUp];
    CGImageRelease(crop); CGImageRelease(image); CGContextRelease(bitmap); CGColorSpaceRelease(color);
    return result;
}

@interface G3PerformanceHUDView : UIView
@property(nonatomic) BOOL fpsOnly;
- (CGSize)fitWithinWidth:(CGFloat)available;
- (void)setFrameSample:(G3HUDFrame)frame system:(G3HUDSystemMetrics)metrics;
@end
@implementation G3PerformanceHUDView {
    UILabel *_metrics;
    UIImage *_thermometer;
    NSAttributedString *_fullText, *_compactText;
    BOOL _chinese;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    _chinese=[NSLocale.preferredLanguages.firstObject hasPrefix:@"zh"];
    self.userInteractionEnabled=NO;
    self.isAccessibilityElement=YES;
    self.accessibilityIdentifier=@"game.performanceOverlay";
    self.backgroundColor=[UIColor colorWithWhite:0 alpha:.45];
    self.layer.cornerRadius=6;
    _metrics=[UILabel new];
    _metrics.textColor=UIColor.whiteColor;
    _metrics.font=[UIFont monospacedDigitSystemFontOfSize:11 weight:UIFontWeightMedium];
    _metrics.textAlignment=NSTextAlignmentLeft;
    _metrics.numberOfLines=1;
    [self addSubview:_metrics];
    // Rasterize once at a larger size to keep antialiased edges subpixel at HUD scale.
    UIImage *image=[UIImage systemImageNamed:@"thermometer.medium"
        withConfiguration:[UIImageSymbolConfiguration configurationWithPointSize:_metrics.font.pointSize*2
            weight:UIImageSymbolWeightMedium scale:UIImageSymbolScaleSmall]];
    image=[image imageWithTintColor:UIColor.whiteColor renderingMode:UIImageRenderingModeAlwaysOriginal];
    _thermometer=g3HUDTightSymbol(image);
    return self;
}
- (NSAttributedString *)row:(NSString *)row thermal:(NSString *)thermal state:(NSInteger)state {
    NSDictionary *attributes=@{NSFontAttributeName:_metrics.font};
    // Device metrics include the actual glyphs above and below the baseline.
    CGRect ink=[thermal boundingRectWithSize:CGSizeMake(CGFLOAT_MAX,CGFLOAT_MAX)
        options:NSStringDrawingUsesDeviceMetrics attributes:attributes context:nil];
    NSTextAttachment *icon=[NSTextAttachment new];
    icon.image=_thermometer;
    CGFloat width=ink.size.height*_thermometer.size.width/_thermometer.size.height;
    icon.bounds=CGRectMake(0,ink.origin.y,width,ink.size.height);
    NSMutableAttributedString *text=[[NSAttributedString attributedStringWithAttachment:icon] mutableCopy];
    NSUInteger start=text.length+1; // Space between the symbol and the thermal label.
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:row]];
    [text addAttributes:attributes range:NSMakeRange(0,text.length)];
    if (state>=NSProcessInfoThermalStateFair) {
        UIColor *color=state>=NSProcessInfoThermalStateSerious ? UIColor.systemRedColor : UIColor.systemOrangeColor;
        [text addAttribute:NSForegroundColorAttributeName value:color range:NSMakeRange(start,thermal.length)];
    }
    return text;
}
- (CGSize)fitWithinWidth:(CGFloat)available {
    // Choose the format from the safe area, independent of the previous background width.
    if (!self.fpsOnly) _metrics.attributedText=available<620 ? _compactText : _fullText;
    CGFloat natural=ceil([_metrics sizeThatFits:CGSizeMake(CGFLOAT_MAX,CGFLOAT_MAX)].width);
    CGSize size=CGSizeMake(MIN(available,natural+16),ceil(_metrics.font.lineHeight)+8);
    // UILabel's font autoshrink leaves attachments at their original size.
    CGFloat scale=natural>0 ? MIN(1,MAX(1,available-16)/natural) : 1;
    _metrics.bounds=CGRectMake(0,0,natural,size.height-8);
    _metrics.center=CGPointMake(size.width/2,size.height/2);
    _metrics.transform=CGAffineTransformMakeScale(scale,scale);
    return size;
}
- (void)setFrameSample:(G3HUDFrame)frame system:(G3HUDSystemMetrics)metrics {
    if (self.fpsOnly) {
        _metrics.text=g3HUDFPSValue(frame);
        self.accessibilityIdentifier=@"game.fpsOverlay";
        self.accessibilityLabel=g3HUDFPSText(frame);
        return;
    }
    self.accessibilityIdentifier=@"game.performanceOverlay";
    const NSInteger state=MIN(3,MAX(0,(NSInteger)metrics.thermal));
    NSString *thermal=(_chinese ? @[@"正常",@"温热",@"过热",@"严重过热"]
        : @[@"Normal",@"Thermal warm",@"Overheated",@"Critical"])[state];
    NSString *resolution=g3HUDResolutionText(frame), *fps=g3HUDFPSText(frame);
    NSString *cpu=metrics.cpu>=0 ? [NSString stringWithFormat:@"%.0f%%",metrics.cpu] : @"--";
    NSString *memory=metrics.memoryGiB>=0 ? [NSString stringWithFormat:@"%.2f GB",metrics.memoryGiB] : @"--";
    NSString *load=frame.gpu.load>=0 ? [NSString stringWithFormat:@"%.0f%%",frame.gpu.load] : @"--";
    NSString *slow=frame.slowPercent>=0 ? [NSString stringWithFormat:@"%.1f%%",frame.slowPercent] : @"--";
    NSString *flow=frame.gpu.flowMS>0 ? [NSString stringWithFormat:@"%.2f ms",frame.gpu.flowMS] : @"--";
    NSString *draw=frame.gpu.drawMS>0 ? [NSString stringWithFormat:@"%.2f ms",frame.gpu.drawMS] : @"--";
    NSString *thermalRow=[@" " stringByAppendingString:thermal];
    NSMutableArray *rows=[NSMutableArray arrayWithObjects:thermalRow,fps,resolution,nil];
    NSUInteger resolutionRow=2;
    [rows addObject:[NSString stringWithFormat:@"%@ %@",_chinese ? @"慢帧" : @"Slow",slow]];
    [rows addObject:[NSString stringWithFormat:@"CPU %@  GPU %@",cpu,load]];
    [rows addObject:[NSString stringWithFormat:@"%@ %@",_chinese ? @"内存" : @"MEM",memory]];
    [rows addObject:[NSString stringWithFormat:@"%@ %@",_chinese ? @"补帧" : @"FG",flow]];
    [rows addObject:[@"GPU " stringByAppendingString:draw]];
    _fullText=[self row:[rows componentsJoinedByString:@"  ·  "] thermal:thermal state:state];
    // Short labels keep every metric on one line on portrait phones too.
    NSString *level=(_chinese ? @[@"常",@"热",@"烫",@"危"] : @[@"N",@"W",@"H",@"!"])[state];
    NSString *compact=[NSString stringWithFormat:@" %@  %@FPS  %@  CPU%@  GPU%@/%@  %@  %@%@  FG%@",
        level,g3HUDFPSValue(frame),resolution,cpu,load,[draw stringByReplacingOccurrencesOfString:@" " withString:@""],
        [memory stringByReplacingOccurrencesOfString:@" " withString:@""],_chinese ? @"慢" : @"S",slow,
        [flow stringByReplacingOccurrencesOfString:@" " withString:@""]];
    _compactText=[self row:compact thermal:level state:state];
    NSString *internal=frame.size ? [NSString stringWithFormat:@"%u×%u",(uint32_t)(frame.size>>32),(uint32_t)frame.size] : @"--";
    NSString *output=frame.drawableSize ? [NSString stringWithFormat:@"%u×%u",(uint32_t)(frame.drawableSize>>32),(uint32_t)frame.drawableSize] : @"--";
    rows[0]=thermal;
    rows[resolutionRow]=[NSString stringWithFormat:_chinese ?
        @"渲染分辨率 %@, 输出分辨率 %@" : @"Render resolution %@, Drawable resolution %@",internal,output];
    self.accessibilityLabel=[rows componentsJoinedByString:@", "];
}
@end
