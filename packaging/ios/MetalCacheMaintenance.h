// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include <dirent.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

// Metal 4 leaves a gpuarchiver-* work directory for each serializer. Follow
// nxnative's startup-only ownership rule (dm/gfx/nvn/nvn_gpuarchiver.m).
// Never walk the shared compiler directory used by unbundled executables.
static inline int g3OpenMetalDirectory(int parent,const char *name) {
    int fd=openat(parent,name,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    if (fd>=0 && (fstat(fd,&st) || st.st_uid!=geteuid())) { close(fd); return -1; }
    return fd;
}

static inline NSArray<NSString *> *g3MetalNames(int fd) {
    int copy=g3OpenMetalDirectory(fd,".");
    if (copy<0) return nil;
    DIR *dir=fdopendir(copy);
    if (!dir) { close(copy); return nil; }
    NSMutableArray *names=[NSMutableArray array];
    for (;;) {
        errno=0;
        struct dirent *entry=readdir(dir);
        if (!entry) { if (errno) names=nil; break; }
        NSString *name=[[NSString alloc] initWithUTF8String:entry->d_name];
        if (!name) { names=nil; break; }
        if (![name isEqual:@"."] && ![name isEqual:@".."]) [names addObject:name];
    }
    closedir(dir);
    return names;
}

static inline BOOL g3MetalSameItem(int parent,const char *name,const struct stat *expected) {
    struct stat st;
    return !fstatat(parent,name,&st,AT_SYMLINK_NOFOLLOW) && st.st_dev==expected->st_dev &&
        st.st_ino==expected->st_ino && st.st_uid==geteuid() && (S_ISDIR(st.st_mode) ||
        (S_ISREG(st.st_mode) && st.st_nlink==1));
}

// Preflight each private work directory before unlinking anything. Anchor
// each level at a directory descriptor. Leave links and foreign data intact.
static inline BOOL g3RemoveMetalWork(int parent,NSString *name) {
    const char *path=name.fileSystemRepresentation;
    if (name.length!=18 || ![name hasPrefix:@"gpuarchiver-"] ||
        strspn(path+12,"0123456789abcdef")!=6) return NO;
    int folder=g3OpenMetalDirectory(parent,path);
    if (folder<0) return NO;
    struct stat original;
    NSArray *children=g3MetalNames(folder);
    BOOL ok=!fstat(folder,&original) && [children containsObject:@"PersistentState"] &&
            [children containsObject:@"PersistentState-lock"];
    NSMutableArray *files=[NSMutableArray array], *directories=[NSMutableArray array];
    for (NSString *child in children) {
        if (!ok) break;
        const char *part=child.fileSystemRepresentation;
        struct stat st;
        ok=!fstatat(folder,part,&st,AT_SYMLINK_NOFOLLOW) && st.st_dev==original.st_dev && st.st_uid==geteuid();
        if (!ok) break;
        if ([child isEqual:@"PersistentState"] || [child isEqual:@"PersistentState-lock"]) {
            ok=S_ISREG(st.st_mode) && st.st_nlink==1;
            [files addObject:@[child,[NSValue valueWithBytes:&st objCType:@encode(struct stat)]]];
            continue;
        }
        if (!S_ISDIR(st.st_mode) || !([child hasPrefix:@"air64_"] || [child hasPrefix:@"applegpu_"] ||
            [child isEqual:@"descriptor"] || [child isEqual:@"reflection"])) { ok=NO; break; }
        int sub=g3OpenMetalDirectory(folder,part);
        if (sub<0) { ok=NO; break; }
        NSArray *contents=g3MetalNames(sub);
        ok=contents!=nil;
        for (NSString *leaf in contents) {
            struct stat item;
            if (fstatat(sub,leaf.fileSystemRepresentation,&item,AT_SYMLINK_NOFOLLOW) ||
                !S_ISREG(item.st_mode) || item.st_nlink!=1 || item.st_dev!=st.st_dev || item.st_uid!=geteuid()) {
                ok=NO; break;
            }
            [files addObject:@[leaf,[NSValue valueWithBytes:&item objCType:@encode(struct stat)],@(sub)]];
        }
        [directories addObject:@[child,[NSValue valueWithBytes:&st objCType:@encode(struct stat)],@(sub)]];
    }
    if (ok) ok=g3MetalSameItem(parent,path,&original);
    for (NSArray *entry in files) {
        if (!ok) break;
        struct stat item;
        [entry[1] getValue:&item size:sizeof(item)];
        int dir=entry.count==3 ? [entry[2] intValue] : folder;
        const char *leaf=[entry[0] fileSystemRepresentation];
        ok=g3MetalSameItem(dir,leaf,&item) && !unlinkat(dir,leaf,0);
    }
    for (NSArray *entry in directories) {
        close([entry[2] intValue]);
        if (!ok) continue;
        struct stat item;
        [entry[1] getValue:&item size:sizeof(item)];
        const char *leaf=[entry[0] fileSystemRepresentation];
        ok=g3MetalSameItem(folder,leaf,&item) && !unlinkat(folder,leaf,AT_REMOVEDIR);
    }
    close(folder);
    return ok && g3MetalSameItem(parent,path,&original) && !unlinkat(parent,path,AT_REMOVEDIR);
}

// Only explicit cold-driver runs discard reusable function/library pairs.
// Metal uses both flat (phone) and device/version-specific directories.
static inline unsigned g3ResetDriverPairs(int folder) {
    unsigned removed=0;
    for (NSString *base in @[@"functions",@"libraries"]) {
        NSString *data=[base stringByAppendingString:@".data"], *list=[base stringByAppendingString:@".list"];
        struct stat a,b;
        if (fstatat(folder,data.fileSystemRepresentation,&a,AT_SYMLINK_NOFOLLOW) ||
            fstatat(folder,list.fileSystemRepresentation,&b,AT_SYMLINK_NOFOLLOW) ||
            !S_ISREG(a.st_mode) || !S_ISREG(b.st_mode) ||
            !g3MetalSameItem(folder,data.fileSystemRepresentation,&a) ||
            !g3MetalSameItem(folder,list.fileSystemRepresentation,&b)) continue;
        if (!unlinkat(folder,list.fileSystemRepresentation,0) && !unlinkat(folder,data.fileSystemRepresentation,0))
            ++removed;
    }
    return removed;
}

static inline unsigned g3ResetDriverCache(int app) {
    int metal=g3OpenMetalDirectory(app,"com.apple.metal");
    if (metal<0) return 0;
    unsigned removed=g3ResetDriverPairs(metal);
    for (NSString *name in g3MetalNames(metal)) {
        const char *label=name.UTF8String;
        if (strspn(label,"0123456789_")!=strlen(label)) continue;
        int sub=g3OpenMetalDirectory(metal,label);
        if (sub>=0) { removed+=g3ResetDriverPairs(sub); close(sub); }
    }
    close(metal);
    return removed;
}
