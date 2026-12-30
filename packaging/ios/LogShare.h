// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>

static NSURL *g3CurrentLogURL(void) {
    NSURL *documents=[NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    return [documents URLByAppendingPathComponent:@"log.txt"];
}

// Share an immutable copy while the current session keeps writing log.txt.
// Each share owns its directory, including concurrent exports and cancellation.
static NSURL *g3CreateLogExport(NSURL *log,NSURL *caches,NSError **error) {
    NSFileManager *files=NSFileManager.defaultManager;
    NSURL *folder=[[caches URLByAppendingPathComponent:@"LogExports" isDirectory:YES]
        URLByAppendingPathComponent:NSUUID.UUID.UUIDString isDirectory:YES];
    if (![files createDirectoryAtURL:folder withIntermediateDirectories:YES attributes:nil error:error]) return nil;
    NSURL *snapshot=[folder URLByAppendingPathComponent:@"log.txt"];
    if ([files copyItemAtURL:log toURL:snapshot error:error]) return snapshot;
    NSError *cleanup=nil;
    if (![files removeItemAtURL:folder error:&cleanup]) NSLog(@"Log export cleanup: %@",cleanup);
    return nil;
}
static void g3RemoveLogExport(NSURL *snapshot) {
    NSError *error=nil;
    if (![NSFileManager.defaultManager removeItemAtURL:snapshot.URLByDeletingLastPathComponent error:&error])
        NSLog(@"Log export cleanup: %@",error);
}
static void g3PrepareLogExport(NSURL *log,NSURL *caches,void (^ready)(NSURL *,NSError *)) {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        NSError *error=nil;
        NSURL *snapshot=g3CreateLogExport(log,caches,&error);
        dispatch_async(dispatch_get_main_queue(), ^{ ready(snapshot,error); });
    });
}
static UIActivityViewController *g3LogShareSheet(NSURL *snapshot,UIView *source,void (^finished)(NSError *)) {
    UIActivityViewController *sheet=[[UIActivityViewController alloc] initWithActivityItems:@[snapshot]
        applicationActivities:nil];
    sheet.popoverPresentationController.sourceView=source;
    sheet.popoverPresentationController.sourceRect=source.bounds;
    sheet.completionWithItemsHandler=^(UIActivityType activity,BOOL completed,NSArray *items,NSError *error) {
        (void)activity; (void)completed; (void)items;
        if (error) NSLog(@"Log export share: %@",error);
        g3RemoveLogExport(snapshot);
        if (finished) dispatch_async(dispatch_get_main_queue(), ^{ finished(error); });
    };
    return sheet;
}
static inline void g3ShareLog(UIViewController *owner,UIButton *source,NSURL *log,NSURL *caches) {
    source.enabled=NO;
    g3PrepareLogExport(log,caches,^(NSURL *snapshot,NSError *error) {
        source.enabled=YES;
        if (snapshot) {
            [owner presentViewController:g3LogShareSheet(snapshot,source,nil) animated:YES completion:nil];
            return;
        }
        UIAlertController *alert=[UIAlertController alertControllerWithTitle:@"无法导出日志"
            message:error.code==NSFileReadNoSuchFileError ? @"还没有日志，请先启动一次游戏。" : error.localizedDescription
            preferredStyle:UIAlertControllerStyleAlert];
        [alert addAction:[UIAlertAction actionWithTitle:@"确定" style:UIAlertActionStyleDefault handler:nil]];
        [owner presentViewController:alert animated:YES completion:nil];
    });
}
