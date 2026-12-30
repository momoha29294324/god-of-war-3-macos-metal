// SPDX-License-Identifier: GPL-2.0-or-later
#import <UIKit/UIKit.h>

// Appearance based on TouchNX ui/apple/ios/PipelineCompilation.m (390c2b35).
// UIKit-only; all access is on the main thread. This view does not own a task.
@interface G3PreparationOverlay : UIView
- (void)showPhase:(NSString *)title done:(NSUInteger)done total:(NSUInteger)total
           failed:(NSUInteger)failed;
@end

@implementation G3PreparationOverlay {
    UILabel *_title, *_count, *_hint;
    UIProgressView *_bar;
    UIActivityIndicatorView *_unknown;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    self.backgroundColor=UIColor.blackColor;
    self.overrideUserInterfaceStyle=UIUserInterfaceStyleDark;
    self.accessibilityIdentifier=@"pipeline.compilation";
    self.accessibilityViewIsModal=YES;
    UILabel *(^label)(UIFont *)=^UILabel *(UIFont *font) {
        UILabel *value=[UILabel new]; value.font=font; value.numberOfLines=0;
        value.textAlignment=NSTextAlignmentCenter; return value;
    };
    _title=label([UIFont preferredFontForTextStyle:UIFontTextStyleHeadline]);
    _title.accessibilityTraits|=UIAccessibilityTraitHeader;
    _count=label([UIFont monospacedDigitSystemFontOfSize:15 weight:UIFontWeightRegular]);
    _hint=label([UIFont preferredFontForTextStyle:UIFontTextStyleFootnote]);
    _hint.textColor=UIColor.whiteColor;
    _bar=[[UIProgressView alloc] initWithProgressViewStyle:UIProgressViewStyleDefault];
    _bar.accessibilityIdentifier=@"pipeline.compilation.progress";
    _unknown=[[UIActivityIndicatorView alloc] initWithActivityIndicatorStyle:UIActivityIndicatorViewStyleMedium];
    _unknown.hidden=YES;
    UIStackView *stack=[[UIStackView alloc] initWithArrangedSubviews:@[_title,_bar,_unknown,_count,_hint]];
    stack.axis=UILayoutConstraintAxisVertical; stack.spacing=16;
    stack.translatesAutoresizingMaskIntoConstraints=NO;
    [self addSubview:stack];
    UILayoutGuide *safe=self.safeAreaLayoutGuide;
    NSLayoutConstraint *width=[stack.widthAnchor constraintEqualToConstant:360]; width.priority=750;
    [NSLayoutConstraint activateConstraints:@[
        [stack.centerXAnchor constraintEqualToAnchor:safe.centerXAnchor],
        [stack.centerYAnchor constraintEqualToAnchor:safe.centerYAnchor], width,
        [stack.leadingAnchor constraintGreaterThanOrEqualToAnchor:safe.leadingAnchor constant:24],
        [stack.trailingAnchor constraintLessThanOrEqualToAnchor:safe.trailingAnchor constant:-24]]];
    return self;
}
- (void)showPhase:(NSString *)title done:(NSUInteger)done total:(NSUInteger)total
           failed:(NSUInteger)failed {
    _title.text=title;
    _bar.hidden=!total;
    _bar.accessibilityLabel=title;
    _bar.progress=total ? (float)MIN(done,total)/(float)total : 0;
    _unknown.hidden=total!=0;
    if (total) [_unknown stopAnimating]; else [_unknown startAnimating];
    _count.hidden=!total;
    _count.text=total ? [NSString stringWithFormat:@"%lu / %lu",(unsigned long)MIN(done,total),(unsigned long)total] : nil;
    _hint.text=failed
        ? [NSString stringWithFormat:@"%lu 条未完成，游戏需要时会重试。",(unsigned long)failed]
        : @"请保持 App 在前台完成准备，已保存的管线会保留。";
}
@end
