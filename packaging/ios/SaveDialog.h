// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>
#include "../../src/runtime_save_info.h"

// Read only the system metadata. Keep the guest's ordering and copy every
// string before returning to the game thread, including the optional new slot.
@interface G3SaveEntry : NSObject
@property(nonatomic,copy) NSString *location, *difficulty, *duration, *date, *iconPath;
@property(nonatomic) BOOL automatic, newSlot;
@end

@implementation G3SaveEntry
static NSString *saveField(const char *s, size_t size) {
    size_t n=strnlen(s,size);
    if (n==size) return nil;
    NSString *value=[[NSString alloc] initWithBytes:s length:n encoding:NSUTF8StringEncoding];
    return [value stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}

static NSString *detailValue(NSString *line) {
    NSRange sep=[line rangeOfCharacterFromSet:[NSCharacterSet characterSetWithCharactersInString:@":："]];
    if (sep.location==NSNotFound) return nil;
    return [[line substringFromIndex:NSMaxRange(sep)] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
}

+ (instancetype)entryForSlot:(const char *)slot param:(const RuntimeSaveParam *)param {
    G3SaveEntry *entry=[self new];
    if (!slot) {
        entry.newSlot=YES;
        entry.location=@"新建存档";
        return entry;
    }
    entry.automatic=!strcmp(slot,"AUTOSAVE");
    NSString *name=param ? saveField(param->subtitle,sizeof(param->subtitle)) : nil;
    // Localized auto-save subtitles start with a parenthesized tag.
    if (entry.automatic && ([name hasPrefix:@"("] || [name hasPrefix:@"（"])) {
        NSRange end=[name rangeOfCharacterFromSet:[NSCharacterSet characterSetWithCharactersInString:@")）"]];
        if (end.location!=NSNotFound && NSMaxRange(end)<name.length)
            name=[[name substringFromIndex:NSMaxRange(end)] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    }
    entry.location=name.length ? name : (saveField(slot,32) ?: @"未知地点");
    if (!param) return entry;
    // CUSA01740 stores difficulty then elapsed time, with localized field names.
    NSString *detail=saveField(param->detail,sizeof(param->detail));
    NSArray *lines=[[detail stringByReplacingOccurrencesOfString:@"\r\n" withString:@"\n"] componentsSeparatedByString:@"\n"];
    if (lines.count>=2) {
        entry.difficulty=detailValue(lines[0]);
        entry.duration=detailValue(lines[1]);
    }
    if (param->mtime>0) {
        time_t stamp=(time_t)param->mtime;
        struct tm local;
        char date[32];
        if (localtime_r(&stamp,&local) && strftime(date,sizeof(date),"%Y-%m-%d %H:%M",&local))
            entry.date=@(date);
    }
    return entry;
}
@end

static NSArray<G3SaveEntry *> *g3SaveEntries(int32_t user,const char dirs[][32],int count,int hasNew) {
    NSMutableArray *entries=[NSMutableArray array];
    if (hasNew) [entries addObject:[G3SaveEntry entryForSlot:NULL param:NULL]];
    for (int i=0;i<count;++i) {
        RuntimeSaveParam param;
        char path[720];
        G3SaveEntry *entry=[G3SaveEntry entryForSlot:dirs[i]
            param:runtime_savedata_param(user,dirs[i],&param) ? NULL : &param];
        if (!runtime_savedata_icon(user,dirs[i],path,sizeof(path))) entry.iconPath=@(path);
        [entries addObject:entry];
    }
    return [entries copy];
}

static UIColor *saveGold(void) { return [UIColor colorWithRed:.93 green:.75 blue:.46 alpha:1]; }
static UIColor *saveIvory(void) { return [UIColor colorWithRed:1 green:.94 blue:.81 alpha:1]; }
static UIColor *saveBronze(void) { return [UIColor colorWithRed:.57 green:.42 blue:.24 alpha:1]; }
static UIColor *saveCrimson(void) { return [UIColor colorWithRed:.46 green:.067 blue:.049 alpha:1]; }

static UIFont *saveTitleFont(CGFloat size) {
    UIFont *base=[UIFont systemFontOfSize:size weight:UIFontWeightBold];
    return [UIFont fontWithDescriptor:[base.fontDescriptor fontDescriptorWithDesign:UIFontDescriptorSystemDesignSerif] size:size];
}

static UILabel *saveText(UIView *owner,NSString *text,CGFloat size,UIColor *color,BOOL display) {
    UILabel *label=[UILabel new];
    label.font=display ? saveTitleFont(size) : [UIFont systemFontOfSize:size weight:UIFontWeightMedium];
    label.text=text;
    label.textColor=color;
    label.adjustsFontSizeToFitWidth=YES;
    label.minimumScaleFactor=.75;
    [owner addSubview:label];
    return label;
}

// Cast bronze rules and a mirrored Greek key on each side of the heading.
@interface G3SaveFrame : UIView
@end
@implementation G3SaveFrame
- (void)drawRect:(CGRect)rect {
    CGFloat w=self.bounds.size.width,h=self.bounds.size.height;
    CGContextRef c=UIGraphicsGetCurrentContext();
    NSArray *colors=@[(id)[UIColor colorWithRed:.23 green:.085 blue:.055 alpha:1].CGColor,
                      (id)[UIColor colorWithRed:.085 green:.066 blue:.06 alpha:1].CGColor,
                      (id)[UIColor colorWithRed:.13 green:.086 blue:.061 alpha:1].CGColor];
    CGFloat stops[]={0,.38,1};
    CGGradientRef gradient=CGGradientCreateWithColors(NULL,(__bridge CFArrayRef)colors,stops);
    CGContextDrawLinearGradient(c,gradient,CGPointZero,CGPointMake(0,h),0);
    CGGradientRelease(gradient);
    [saveBronze() setStroke];
    CGContextStrokeRect(c,CGRectInset(self.bounds,.5,.5));
    CGContextSetLineWidth(c,1.25);
    for (int side=0;side<2;++side) {
        CGContextSaveGState(c);
        if (side) { CGContextTranslateCTM(c,w,0); CGContextScaleCTM(c,-1,1); }
        CGFloat end=w/2-67;
        CGContextMoveToPoint(c,14,25);
        for (CGFloat x=14;x+20<end-6 && x<74;x+=20) {
            CGContextAddLineToPoint(c,x,18); CGContextAddLineToPoint(c,x+15,18);
            CGContextAddLineToPoint(c,x+15,27); CGContextAddLineToPoint(c,x+6,27);
            CGContextAddLineToPoint(c,x+6,23); CGContextAddLineToPoint(c,x+10,23);
            CGContextMoveToPoint(c,x+20,25); CGContextAddLineToPoint(c,x+20,32);
            CGContextAddLineToPoint(c,x,32); CGContextAddLineToPoint(c,x,25);
            CGContextMoveToPoint(c,x+20,25);
        }
        CGContextAddLineToPoint(c,end,25);
        CGContextStrokePath(c);
        [saveGold() setFill];
        CGContextTranslateCTM(c,end,25);
        CGContextRotateCTM(c,M_PI_4);
        CGContextFillRect(c,CGRectMake(-3,-3,6,6));
        CGContextRestoreGState(c);
    }
}
@end

@interface G3SaveRow : UIControl
- (instancetype)initWithEntry:(G3SaveEntry *)entry queue:(NSOperationQueue *)queue;
@end
@implementation G3SaveRow {
    UIImageView *_picture;
    UILabel *_place,*_kind,*_difficulty,*_duration,*_date;
}
+ (Class)layerClass { return CAGradientLayer.class; }
- (instancetype)initWithEntry:(G3SaveEntry *)entry queue:(NSOperationQueue *)queue {
    if (!(self=[super initWithFrame:CGRectZero])) return nil;
    self.isAccessibilityElement=YES;
    self.layer.borderWidth=1;
    _picture=[UIImageView new];
    _picture.clipsToBounds=YES;
    _picture.backgroundColor=[UIColor colorWithWhite:.06 alpha:1];
    _picture.tintColor=saveGold();
    _picture.layer.borderWidth=1;
    _picture.layer.borderColor=saveBronze().CGColor;
    _picture.contentMode=UIViewContentModeCenter;
    _picture.image=[UIImage systemImageNamed:entry.newSlot ? @"plus" : @"photo"];
    [self addSubview:_picture];
    _place=saveText(self,entry.location,21,saveIvory(),YES);
    self.accessibilityLabel=entry.location;
    if (!entry.newSlot) {
        _kind=saveText(self,entry.automatic ? @"自动存档" : @"手动存档",13,saveGold(),NO);
        _difficulty=saveText(self,[@"难度  " stringByAppendingString:entry.difficulty.length ? entry.difficulty : @"—"],14,saveIvory(),NO);
        _duration=saveText(self,[@"游玩  " stringByAppendingString:entry.duration.length ? entry.duration : @"—"],13,saveGold(),NO);
        _date=saveText(self,entry.date ?: @"保存时间未知",13,saveIvory(),NO);
        _kind.textAlignment=_duration.textAlignment=NSTextAlignmentRight;
        self.accessibilityValue=[@[_kind.text,_difficulty.text,_duration.text,_date.text] componentsJoinedByString:@"，"];
    }
    if (entry.iconPath.length) {
        __weak UIImageView *target=_picture;
        [queue addOperationWithBlock:^{
            UIImage *source=[UIImage imageWithContentsOfFile:entry.iconPath];
            UIImage *image=[source imageByPreparingThumbnailOfSize:CGSizeMake(400,225)];
            if (!image) return;
            dispatch_async(dispatch_get_main_queue(), ^{
                UIImageView *picture=target;
                picture.contentMode=UIViewContentModeScaleAspectFill;
                picture.image=image;
            });
        }];
    }
    self.selected=NO;
    return self;
}
- (void)setSelected:(BOOL)selected {
    [super setSelected:selected];
    self.accessibilityTraits=UIAccessibilityTraitButton | (selected ? UIAccessibilityTraitSelected : 0);
    CAGradientLayer *fill=(CAGradientLayer *)self.layer;
    fill.startPoint=CGPointMake(0,.5);
    fill.endPoint=CGPointMake(1,.5);
    UIColor *shade=[UIColor colorWithRed:.09 green:.055 blue:.04 alpha:1];
    fill.colors=selected ? @[(id)saveCrimson().CGColor,(id)[UIColor colorWithRed:.22 green:.04 blue:.03 alpha:1].CGColor]
                         : @[(id)[UIColor colorWithWhite:.045 alpha:1].CGColor,(id)shade.CGColor];
    self.layer.borderColor=(selected ? saveGold() : [saveBronze() colorWithAlphaComponent:.35]).CGColor;
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGFloat w=self.bounds.size.width,h=self.bounds.size.height;
    CGFloat imageWidth=MIN(floor((h-16)*16/9),floor(w*.28));
    CGFloat x=imageWidth+22, width=w-x-14;
    _picture.frame=CGRectMake(9,(h-imageWidth*9/16)/2,imageWidth,imageWidth*9/16);
    if (!_kind) { _place.frame=CGRectMake(x,0,width,h); return; }
    _place.frame=CGRectMake(x,8,width-66,27);
    _kind.frame=CGRectMake(w-74,10,60,22);
    _difficulty.frame=CGRectMake(x,36,width,20);
    BOOL narrow=width<245;
    _date.frame=CGRectMake(x,h-29,narrow ? width : width-112,20);
    _duration.frame=CGRectMake(narrow ? x : w-124,narrow ? 58 : h-29,narrow ? width : 110,20);
    _duration.textAlignment=narrow ? NSTextAlignmentLeft : NSTextAlignmentRight;
}
@end

@interface G3SaveDialog : UIViewController
- (instancetype)initWithType:(uint32_t)type entries:(NSArray<G3SaveEntry *> *)entries
                  completion:(void (^)(int choice))completion;
@end
@implementation G3SaveDialog {
    uint32_t _type;
    NSArray<G3SaveEntry *> *_entries;
    void (^_completion)(int);
    NSOperationQueue *_images;
    G3SaveFrame *_panel;
    UILabel *_heading,*_counter;
    UIButton *_cancel,*_accept;
    UIScrollView *_scroll;
    NSArray<G3SaveRow *> *_rows;
    G3SaveRow *_current;
}
- (instancetype)initWithType:(uint32_t)type entries:(NSArray<G3SaveEntry *> *)entries
                  completion:(void (^)(int))completion {
    if (!(self=[super initWithNibName:nil bundle:nil])) return nil;
    _type=type;
    _entries=[entries copy];
    _completion=[completion copy];
    self.modalPresentationStyle=UIModalPresentationOverFullScreen;
    self.modalTransitionStyle=UIModalTransitionStyleCrossDissolve;
    return self;
}
- (BOOL)prefersStatusBarHidden { return YES; }
- (UIButton *)button:(NSString *)text action:(SEL)selector {
    UIButton *button=[UIButton buttonWithType:UIButtonTypeCustom];
    button.titleLabel.font=saveTitleFont(18);
    [button setTitle:text forState:UIControlStateNormal];
    [button setTitleColor:saveIvory() forState:UIControlStateNormal];
    [button setTitleColor:saveGold() forState:UIControlStateHighlighted];
    [button addTarget:self action:selector forControlEvents:UIControlEventTouchUpInside];
    [_panel addSubview:button];
    return button;
}
- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor=[UIColor colorWithWhite:.015 alpha:.74];
    self.view.accessibilityViewIsModal=YES;
    _panel=[G3SaveFrame new];
    _panel.contentMode=UIViewContentModeRedraw;
    [self.view addSubview:_panel];
    _heading=saveText(_panel,_type==1 ? @"保存游戏" : _type==2 ? @"载入存档" : @"删除存档",24,saveGold(),YES);
    _heading.textAlignment=NSTextAlignmentCenter;
    _heading.accessibilityTraits=UIAccessibilityTraitHeader;
    _scroll=[UIScrollView new];
    _scroll.contentInsetAdjustmentBehavior=UIScrollViewContentInsetAdjustmentNever;
    _scroll.indicatorStyle=UIScrollViewIndicatorStyleWhite;
    [_panel addSubview:_scroll];
    _images=[NSOperationQueue new];
    _images.maxConcurrentOperationCount=1;
    _images.qualityOfService=NSQualityOfServiceUserInitiated;
    NSMutableArray *rows=[NSMutableArray array];
    for (G3SaveEntry *entry in _entries) {
        G3SaveRow *row=[[G3SaveRow alloc] initWithEntry:entry queue:_images];
        row.tag=rows.count;
        row.accessibilityIdentifier=[NSString stringWithFormat:@"save.slot.%ld",(long)row.tag];
        [row addTarget:self action:@selector(selectRow:) forControlEvents:UIControlEventTouchUpInside];
        [_scroll addSubview:row];
        [rows addObject:row];
    }
    _rows=[rows copy];
    _counter=saveText(_panel,nil,14,saveGold(),NO);
    _counter.textAlignment=NSTextAlignmentCenter;
    _cancel=[self button:@"取消" action:@selector(cancelChoice)];
    _accept=[self button:nil action:@selector(acceptChoice)];
    _accept.backgroundColor=saveCrimson();
    _accept.layer.borderWidth=1;
    _accept.layer.borderColor=saveGold().CGColor;
    [self selectRow:_rows.firstObject];
}
- (void)viewDidLayoutSubviews {
    [super viewDidLayoutSubviews];
    CGRect safe=CGRectInset(self.view.safeAreaLayoutGuide.layoutFrame,8,4);
    CGFloat w=MIN(700,safe.size.width);
    // Fit whole rows where possible. Keep the last choice reachable on short screens.
    CGFloat step=w<430 ? 116 : 94;
    CGFloat visible=MAX(1,MIN(_rows.count,floor((safe.size.height-104)/step)));
    CGFloat content=step*_rows.count-6;
    CGFloat h=MIN(safe.size.height,visible*step+104);
    _panel.frame=CGRectMake(floor(CGRectGetMidX(safe)-w/2),floor(CGRectGetMidY(safe)-h/2),w,h);
    _heading.frame=CGRectMake(0,0,w,50);
    _scroll.frame=CGRectMake(8,50,w-16,h-110);
    _scroll.contentSize=CGSizeMake(w-16,content);
    for (G3SaveRow *row in _rows) row.frame=CGRectMake(4,row.tag*step,w-24,step-6);
    CGFloat button=MIN(130,w*.32);
    _cancel.frame=CGRectMake(12,h-52,button,44);
    _counter.frame=CGRectMake(button+12,h-52,w-2*button-24,44);
    _accept.frame=CGRectMake(w-button-12,h-52,button,44);
}
- (void)viewDidAppear:(BOOL)animated {
    [super viewDidAppear:animated];
    [_scroll flashScrollIndicators];
}
- (void)selectRow:(G3SaveRow *)row {
    _current.selected=NO;
    _current=row;
    row.selected=YES;
    _counter.text=[NSString stringWithFormat:@"%ld  /  %ld",(long)row.tag+1,(long)_rows.count];
    NSString *action=_type==1 ? (_entries[row.tag].newSlot ? @"新建" : @"覆盖") : _type==2 ? @"载入" : @"删除";
    [_accept setTitle:action forState:UIControlStateNormal];
    _accept.accessibilityValue=row.accessibilityLabel;
    [_scroll scrollRectToVisible:row.frame animated:!UIAccessibilityIsReduceMotionEnabled()];
}
- (void)finish:(int)choice {
    if (!_completion) return;
    void (^done)(int)=_completion;
    _completion=nil;
    self.view.userInteractionEnabled=NO;
    [_images cancelAllOperations];
    // Keep guest input captured until UIKit has released the presenter.
    [self dismissViewControllerAnimated:!UIAccessibilityIsReduceMotionEnabled() completion:^{ done(choice); }];
}
- (void)acceptChoice { [self finish:(int)_current.tag]; }
- (void)cancelChoice { [self finish:-2]; }
- (BOOL)accessibilityPerformEscape { [self cancelChoice]; return YES; }
@end
