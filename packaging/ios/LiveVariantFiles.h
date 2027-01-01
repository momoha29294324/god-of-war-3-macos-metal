// SPDX-License-Identifier: GPL-2.0-or-later
// Private companion to pso_user.tsv: accepted runtime specializations only.
// Never load this through Documents, an import picker, or a shared image.
#pragma once
#import <Foundation/Foundation.h>
#import <dirent.h>
#import <fcntl.h>
#import <sys/stat.h>
#import <sys/file.h>
#import <unistd.h>

// A whole campaign meets far more variants than one fight: keep them all.
#if TARGET_OS_OSX
enum { G3LiveDiskRecords=4096, G3LiveDiskFile=G3LiveRecordFileLimit, G3LiveDiskScan=8192 };
#else
enum { G3LiveDiskRecords=512, G3LiveDiskFile=G3LiveRecordFileLimit, G3LiveDiskScan=1024 };
#endif
static BOOL g3LiveHex(NSString *s) {
    if (![s isKindOfClass:NSString.class] || s.length!=64) return NO;
    return [s rangeOfCharacterFromSet:[[NSCharacterSet characterSetWithCharactersInString:
        @"0123456789abcdef"] invertedSet]].location==NSNotFound;
}
static BOOL g3VariantFilename(NSString *s) {
    return s.length==133 && [[s substringWithRange:NSMakeRange(64,1)] isEqual:@"-"] &&
           [[s substringFromIndex:129] isEqual:@".g3v"] && g3LiveHex([s substringToIndex:64]) &&
           g3LiveHex([s substringWithRange:NSMakeRange(65,64)]);
}
static int g3VariantFolder(NSURL *url,BOOL create) {
    if (!url.isFileURL) return -1;
    if (create && ![NSFileManager.defaultManager createDirectoryAtURL:url.URLByDeletingLastPathComponent
                                      withIntermediateDirectories:YES attributes:nil error:nil]) return -1;
    int parent=open(url.URLByDeletingLastPathComponent.fileSystemRepresentation,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
    if (parent<0) return -1;
    const char *leaf=url.lastPathComponent.fileSystemRepresentation;
    if (create && mkdirat(parent,leaf,0700) && errno!=EEXIST) { close(parent);return -1; }
    int dir=openat(parent,leaf,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
    close(parent);
    struct stat st;
    if (dir>=0 && (fstat(dir,&st) || st.st_uid!=geteuid() || (st.st_mode&077))) {close(dir);return -1;}
    return dir;
}
static NSData *g3VariantRead(int dir,NSString *name) {
    if (dir<0 || !g3VariantFilename(name)) return nil;
    int fd=openat(dir,name.fileSystemRepresentation,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return nil;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 || st.st_uid!=geteuid() ||
        (st.st_mode&077) || st.st_size<1 || st.st_size>G3LiveDiskFile) {close(fd);return nil;}
    NSMutableData *data=[NSMutableData dataWithLength:(NSUInteger)st.st_size];
    size_t at=0;
    while (at<data.length) {
        ssize_t n=read(fd,(uint8_t *)data.mutableBytes+at,data.length-at);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) {close(fd);return nil;}
        at+=(size_t)n;
    }
    close(fd);
    return data;
}
static NSArray<NSString *> *g3VariantNames(int dir) {
    if (dir<0) return @[];
    int copy=openat(dir,".",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    DIR *dp=copy<0 ? NULL : fdopendir(copy);
    if (!dp) {if (copy>=0) close(copy);return @[];}
    struct dirent *de;
    NSMutableArray *files=[NSMutableArray array];
    for (unsigned inspected=0;inspected<G3LiveDiskScan && (de=readdir(dp));inspected++) {
        NSString *name=[[NSString alloc] initWithUTF8String:de->d_name];
        struct stat st;
        if (!g3VariantFilename(name) || fstatat(dir,de->d_name,&st,AT_SYMLINK_NOFOLLOW) ||
            !S_ISREG(st.st_mode) || st.st_uid!=geteuid() || st.st_nlink!=1 || (st.st_mode&077)) continue;
        [files addObject:@[name,@((int64_t)st.st_mtimespec.tv_sec),@((long)st.st_mtimespec.tv_nsec)]];
    }
    closedir(dp);
    [files sortUsingComparator:^NSComparisonResult(NSArray *a,NSArray *b) {
        NSComparisonResult r=[b[1] compare:a[1]];
        return r==NSOrderedSame ? [b[2] compare:a[2]] : r;
    }];
    NSMutableArray *names=[NSMutableArray arrayWithCapacity:files.count];
    for (NSArray *entry in files) [names addObject:entry[0]];
    return names;
}
static void g3VariantWrite(NSURL *dirURL,NSString *name,NSData *payload) {
    if (!g3VariantFilename(name) || !payload.length || payload.length>G3LiveDiskFile) return;
    int dir=g3VariantFolder(dirURL,YES);
    if (dir<0) return;
    int lease=openat(dir,".lease",O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK,0600);
    struct stat st;
    if (lease<0 || fstat(lease,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 ||
        st.st_uid!=geteuid() || (st.st_mode&077) || flock(lease,LOCK_EX|LOCK_NB)) {
        if (lease>=0) close(lease);
        close(dir);return;
    }
    const char *destination=name.fileSystemRepresentation;
    BOOL canWrite=NO;
    if (!fstatat(dir,destination,&st,AT_SYMLINK_NOFOLLOW))
        canWrite=S_ISREG(st.st_mode) && st.st_nlink==1 && st.st_uid==geteuid() && !(st.st_mode&077);
    else canWrite=errno==ENOENT;
    if (canWrite) {
        if ([g3VariantRead(dir,name) isEqual:payload]) {
            utimensat(dir,destination,NULL,AT_SYMLINK_NOFOLLOW);
            close(lease);
            close(dir);
            return;
        }
        g3WriteCacheData(dir,name,payload);
    }
    NSArray *files=g3VariantNames(dir);
    for (NSUInteger i=G3LiveDiskRecords;i<files.count;i++) {
        NSString *old=files[i];
        if (![old isEqual:name]) unlinkat(dir,old.fileSystemRepresentation,0);
    }
    close(lease);
    close(dir);
}
