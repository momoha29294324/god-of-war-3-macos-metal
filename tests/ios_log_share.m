// SPDX-License-Identifier: GPL-2.0-or-later
// Run through simctl spawn with a task-owned scratch directory argument.
#import "../packaging/ios/LogShare.h"
#include <assert.h>

@interface G3LogPresenter : UIViewController
@property(nonatomic,strong) UIViewController *shared;
@end
@implementation G3LogPresenter
- (void)presentViewController:(UIViewController *)controller animated:(BOOL)animated completion:(void (^)(void))completion {
    self.shared=controller;
    if (completion) completion();
}
@end

static void waitForPresentation(G3LogPresenter *owner) {
    // Allow the cold simulator share service to start. Return as soon as presented.
    NSDate *deadline=[NSDate dateWithTimeIntervalSinceNow:30];
    while (!owner.shared && deadline.timeIntervalSinceNow>0)
        [[NSRunLoop mainRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:.01]];
    assert(owner.shared);
}

int main(int argc,const char **argv) { @autoreleasepool {
    assert(argc==2);
    NSFileManager *files=NSFileManager.defaultManager;
    NSURL *root=[NSURL fileURLWithPath:@(argv[1]) isDirectory:YES];
    assert([files createDirectoryAtURL:root withIntermediateDirectories:NO attributes:nil error:nil]);
    NSURL *log=[root URLByAppendingPathComponent:@"log.txt"];
    NSData *original=[@"session one\n" dataUsingEncoding:NSUTF8StringEncoding];
    assert([original writeToURL:log atomically:YES]);
    NSError *error=nil;
    NSURL *first=g3CreateLogExport(log,root,&error),*second=g3CreateLogExport(log,root,&error);
    assert(first && second && !error && ![first isEqual:second]);
    assert([[@"session two\n" dataUsingEncoding:NSUTF8StringEncoding] writeToURL:log atomically:YES]);
    assert([[NSData dataWithContentsOfURL:first] isEqual:original]);
    UIButton *button=[UIButton buttonWithType:UIButtonTypeSystem];
    button.frame=CGRectMake(0,0,200,44);
    UIActivityViewController *sheet=g3LogShareSheet(first,button,nil);
    assert(sheet.popoverPresentationController.sourceView==button);
    assert(CGRectEqualToRect(sheet.popoverPresentationController.sourceRect,button.bounds));
    sheet.completionWithItemsHandler(nil,NO,nil,nil);
    assert(![files fileExistsAtPath:first.path] && [files fileExistsAtPath:second.path]);
    g3RemoveLogExport(second);

    G3LogPresenter *owner=[G3LogPresenter new];
    g3ShareLog(owner,button,log,root);
    assert(!button.enabled);
    waitForPresentation(owner);
    assert(button.enabled && [owner.shared isKindOfClass:UIActivityViewController.class]);
    ((UIActivityViewController *)owner.shared).completionWithItemsHandler(UIActivityTypeCopyToPasteboard,YES,nil,nil);
    NSURL *exports=[root URLByAppendingPathComponent:@"LogExports"];
    assert([files contentsOfDirectoryAtURL:exports includingPropertiesForKeys:nil options:0 error:nil].count==0);
    assert([files removeItemAtURL:log error:nil]);
    owner.shared=nil;
    g3ShareLog(owner,button,log,root);
    waitForPresentation(owner);
    assert(button.enabled && [owner.shared isKindOfClass:UIAlertController.class]);
    assert([((UIAlertController *)owner.shared).title isEqual:@"无法导出日志"]);
    assert([((UIAlertController *)owner.shared).message containsString:@"请先启动一次游戏"]);
    assert([files contentsOfDirectoryAtURL:exports includingPropertiesForKeys:nil options:0 error:nil].count==0);
    assert([files removeItemAtURL:root error:nil]);
    puts("log snapshot isolation, native share sheet, completion/cancel cleanup and missing log passed");
    return 0;
} }
