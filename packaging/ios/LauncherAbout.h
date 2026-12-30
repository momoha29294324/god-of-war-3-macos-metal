// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <sys/sysctl.h>

// Build details and author contacts match TouchNX's settings.
static NSString *g3AboutDevice(void) {
    NSString *model=NSProcessInfo.processInfo.environment[@"SIMULATOR_MODEL_IDENTIFIER"];
    if (!model) {
        char machine[256]={0};
        size_t length=sizeof(machine);
        if (sysctlbyname("hw.machine",machine,&length,NULL,0)==0) model=@(machine);
    }
    UIDevice *device=UIDevice.currentDevice;
    NSString *system=device.userInterfaceIdiom==UIUserInterfaceIdiomPad ? @"iPadOS" : device.systemName;
    return [NSString stringWithFormat:@"%@ · %@ %@",model ?: device.model,system,device.systemVersion];
}
static NSString *g3AboutCommit(NSString *revision) {
    if (!revision.length) return @"—";
    NSString *shortRevision=[revision substringToIndex:MIN(6,revision.length)];
    return [shortRevision stringByAppendingString:[revision hasSuffix:@"+dirty"] ? @"+dirty" : @""];
}
static NSString *g3AboutBuildTime(NSString *timestamp) {
    if (!timestamp.length) return @"—";
    NSDate *date=[[[NSISO8601DateFormatter alloc] init] dateFromString:timestamp];
    if (!date) return @"—";
    NSDateFormatter *formatter=[NSDateFormatter new];
    formatter.dateStyle=NSDateFormatterMediumStyle;
    formatter.timeStyle=NSDateFormatterMediumStyle;
    return [formatter stringFromDate:date];
}

@interface G3LauncherAbout : UIView
- (instancetype)initWithBuild:(NSDictionary *)build;
@end
@implementation G3LauncherAbout {
    UILabel *_section;
    NSArray<UILabel *> *_names, *_values;
    NSArray<UIView *> *_rules;
}
- (instancetype)initWithBuild:(NSDictionary *)build {
    if (!(self=[super initWithFrame:CGRectZero])) return nil;
    self.accessibilityIdentifier=@"launcher.about";
    _section=g3Text(self,@"关于");
    _section.textAlignment=NSTextAlignmentLeft;
    _section.textColor=g3Gold();
    _names=@[g3Text(self,@"设备 / 系统"),g3Text(self,@"提交版本"),g3Text(self,@"构建时间"),
             g3Text(self,@"作者"),g3Text(self,@"QQ 群"),g3Text(self,@"作者 QQ"),g3Text(self,@"哔哩哔哩")];
    _values=@[g3Text(self,g3AboutDevice()),g3Text(self,g3AboutCommit(build[@"revision"])),
              g3Text(self,g3AboutBuildTime(build[@"built"])),g3Text(self,@"南方"),
              g3Text(self,@"1132973525"),g3Text(self,@"313469214"),g3Text(self,@"可不能太乐")];
    NSMutableArray *rules=[NSMutableArray array];
    for (NSUInteger i=0;i<_names.count;i++) [rules addObject:g3Rule(self)];
    _rules=rules;
    for (NSUInteger i=0;i<_names.count;i++) {
        _names[i].textAlignment=NSTextAlignmentLeft;
        _values[i].textAlignment=NSTextAlignmentRight;
        _values[i].numberOfLines=2;
        _values[i].accessibilityLabel=_names[i].text;
        _values[i].accessibilityValue=_values[i].text;
        _names[i].isAccessibilityElement=NO;
    }
    _values[0].accessibilityIdentifier=@"launcher.about.device";
    return self;
}
- (CGSize)sizeThatFits:(CGSize)size {
    return CGSizeMake(size.width,MAX(58,MIN(68,size.height/6))*(_names.count+1));
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGFloat width=self.bounds.size.width,row=self.bounds.size.height/(_names.count+1);
    _section.frame=CGRectMake(0,0,width,row);
    _section.font=[UIFont systemFontOfSize:18 weight:UIFontWeightSemibold];
    for (NSUInteger i=0;i<_names.count;i++) {
        _rules[i].frame=CGRectMake(0,(i+1)*row,width,.5);
        _names[i].font=_values[i].font=[UIFont systemFontOfSize:15 weight:UIFontWeightMedium];
        _names[i].frame=CGRectMake(0,(i+1)*row,width*.3,row);
        _values[i].frame=CGRectMake(width*.32,(i+1)*row,width*.68,row);
    }
}
@end
