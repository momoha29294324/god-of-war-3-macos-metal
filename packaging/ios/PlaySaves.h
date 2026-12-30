// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include <errno.h>
#include <sys/stat.h>

extern int runtime_savedata_set_primary_directory(const char *path);

// Reject links and files at the save root, including a dangling link in Files.
static int g3SaveDirectoryState(NSString *path) {
    struct stat st;
    if (lstat(path.fileSystemRepresentation,&st)) return errno==ENOENT ? 0 : -1;
    return S_ISDIR(st.st_mode) ? 1 : -1;
}

// Only save slots belong in Files. Keep temp0, download0 and data private.
// Return a player-facing error before boot if migration cannot finish.
static NSString *g3PreparePlaySaves(NSString *user, NSString *documents, BOOL opening) {
    NSString *relative=opening ? @"opening/save" : @"save";
    NSString *target=[documents stringByAppendingPathComponent:relative];
    NSString *parent=target.stringByDeletingLastPathComponent;
    NSString *source=[user stringByAppendingPathComponent:@"savedata/1/CUSA01740"];
    NSString *memory=[source stringByAppendingString:@".memory"];
    NSString *failure=[NSString stringWithFormat:@"无法准备存档。请检查「文件」中的 %@ 目录和可用空间。",relative];
    NSFileManager *fm=NSFileManager.defaultManager;
    if (!user.length || !documents.length || g3SaveDirectoryState(parent)<0 ||
        ![fm createDirectoryAtPath:parent withIntermediateDirectories:YES attributes:nil error:nil]) return failure;
    int old=g3SaveDirectoryState(source), blob=g3SaveDirectoryState(memory), current=g3SaveDirectoryState(target);
    if (old<0 || blob<0 || current<0) return failure;
    if (old || blob) {
        if (current) return [NSString stringWithFormat:
            @"发现旧存档。请先在「文件」中将 %@ 文件夹改名，再重新启动游戏以迁移旧存档。",relative];
        // Stage the optional memory blob beside the slots before moving the
        // whole tree. A restart between moves continues from the staged tree.
        if (blob && (![fm createDirectoryAtPath:source withIntermediateDirectories:YES attributes:nil error:nil] ||
                     ![fm moveItemAtPath:memory toPath:[source stringByAppendingPathComponent:@".memory"] error:nil]))
            return failure;
        if (![fm moveItemAtPath:source toPath:target error:nil]) return failure;
    } else if (!current && ![fm createDirectoryAtPath:target withIntermediateDirectories:NO attributes:nil error:nil]) {
        return failure;
    }
    return runtime_savedata_set_primary_directory(target.fileSystemRepresentation) ? failure : nil;
}
