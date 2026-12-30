// SPDX-License-Identifier: GPL-2.0-or-later
// Build for arm64-apple-ios26.0-simulator with -fobjc-arc -fblocks and
// UIKit, Foundation, QuartzCore, CoreGraphics. Run via simctl spawn.
#import "../packaging/ios/SaveDialog.h"
#include <assert.h>

static NSString *icon;
int runtime_savedata_icon(int32_t user,const char *dir,char *out,size_t size) {
    assert(user==1);
    if (strcmp(dir,"AUTOSAVE") || !icon) return -1;
    return strlcpy(out,icon.fileSystemRepresentation,size)>=size ? -1 : 0;
}
int runtime_savedata_param(int32_t user,const char *dir,void *out) {
    assert(user==1);
    RuntimeSaveParam *param=out;
    *param=(RuntimeSaveParam){.mtime=1700000000};
    if (!strcmp(dir,"AUTOSAVE")) {
        strcpy(param->subtitle,"(Auto Save) Coast");
        strcpy(param->detail,"Difficulty: God (Normal)\nPlay time: 0:01:11");
    } else if (!strcmp(dir,"SD-123")) {
        strcpy(param->subtitle,"廣場");
        strcpy(param->detail,"難度：神（普通）\r\n遊玩時間: 3:28:02");
    } else return -1;
    return 0;
}

// Simulate UIKit's dismissal completion without an application window.
@interface SaveFixture : G3SaveDialog
@end
@implementation SaveFixture
- (void)dismissViewControllerAnimated:(BOOL)animated completion:(void (^)(void))done { done(); }
@end

static void fire(UIControl *control) {
    id target=control.allTargets.anyObject;
    NSArray *actions=[control actionsForTarget:target forControlEvent:UIControlEventTouchUpInside];
    assert(actions.count==1);
    SEL selector=NSSelectorFromString(actions.firstObject);
    NSMethodSignature *signature=[target methodSignatureForSelector:selector];
    NSInvocation *call=[NSInvocation invocationWithMethodSignature:signature];
    call.selector=selector;
    if (signature.numberOfArguments==3) [call setArgument:&control atIndex:2];
    [call invokeWithTarget:target];
}

static void checkLayout(G3SaveDialog *dialog,CGSize size) {
    dialog.view.frame=(CGRect){CGPointZero,size};
    [dialog.view setNeedsLayout];
    [dialog.view layoutIfNeeded];
    UIView *panel=[dialog valueForKey:@"panel"];
    assert(CGRectContainsRect(dialog.view.bounds,panel.frame));
    UIScrollView *scroll=[dialog valueForKey:@"scroll"];
    UIButton *accept=[dialog valueForKey:@"accept"];
    assert(!CGRectIntersectsRect(scroll.frame,accept.frame));
    for (G3SaveRow *row in [dialog valueForKey:@"rows"]) {
        [row layoutIfNeeded];
        for (UIView *view in row.subviews) {
            assert(CGRectContainsRect(row.bounds,view.frame));
            for (UIView *other in row.subviews)
                assert(other==view || !CGRectIntersectsRect(view.frame,other.frame));
        }
    }
}

int main(int argc,char **argv) {
    @autoreleasepool {
        if (argc>1) icon=@(argv[1]);
        char dirs[3][32]={"AUTOSAVE","SD-123","SD-456"};
        NSArray<G3SaveEntry *> *entries=g3SaveEntries(1,dirs,3,1);
        assert(entries.count==4 && entries[0].newSlot && entries[1].automatic);
        assert([entries[1].location isEqual:@"Coast"] && [entries[1].duration isEqual:@"0:01:11"]);
        assert([entries[1].difficulty isEqual:@"God (Normal)"] && entries[1].date.length==16);
        assert([entries[2].difficulty isEqual:@"神（普通）"] && [entries[2].duration isEqual:@"3:28:02"]);
        assert([entries[3].location isEqual:@"SD-456"] && !entries[3].difficulty);
        RuntimeSaveParam malformed={0};
        memset(malformed.subtitle,'x',sizeof(malformed.subtitle));
        assert([[G3SaveEntry entryForSlot:dirs[2] param:&malformed].location isEqual:@"SD-456"]);
        for (int type=1;type<=3;++type) {
            __block int result=-1;
            NSArray *slots=type==1 ? entries : g3SaveEntries(1,dirs,3,0);
            SaveFixture *dialog=[[SaveFixture alloc] initWithType:type entries:slots completion:^(int choice){
                assert(result==-1);
                result=choice;
            }];
            checkLayout(dialog,CGSizeMake(375,667));
            checkLayout(dialog,CGSizeMake(568,320));
            checkLayout(dialog,CGSizeMake(852,393));
            NSArray *rows=[dialog valueForKey:@"rows"];
            UIButton *accept=[dialog valueForKey:@"accept"];
            assert([rows[0] isSelected]);
            if (type==1) assert([[accept titleForState:UIControlStateNormal] isEqual:@"新建"]);
            if (icon && type==2) {
                [[dialog valueForKey:@"images"] waitUntilAllOperationsAreFinished];
                [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:.1]];
                UIImageView *image=[rows[0] valueForKey:@"picture"];
                assert(image.image && image.contentMode==UIViewContentModeScaleAspectFill);
            }
            fire(rows[1]);
            assert(result==-1 && ![rows[0] isSelected] && [rows[1] isSelected]);
            assert([[accept titleForState:UIControlStateNormal] isEqual:(type==1 ? @"覆盖" : type==2 ? @"载入" : @"删除")]);
            fire(type==3 ? [dialog valueForKey:@"cancel"] : accept);
            [dialog accessibilityPerformEscape];
            assert(result==(type==3 ? -2 : 1));
        }
        puts("iOS save metadata, layout, thumbnails and choices passed");
    }
    return 0;
}
