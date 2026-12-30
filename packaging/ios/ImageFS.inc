// SPDX-License-Identifier: GPL-2.0-or-later
/* Included by runtime_file.c. The read-only mount and its index stay alive for
 * the whole guest session. Save files use ordinary sandbox descriptors. */
#include "Blocks.h"
#include "FirstBattleReplay.h"
#if G3_AIR_OPENING_ROUTE_TRACE
#include "AirOpeningRouteTrace.h"
static unsigned g3AirRouteLines;
static int g3AirRouteEnabled;
static int g3AirRouteAdmit(void) {
    if(!g3AirRouteEnabled)return 0;
    if(g3AirRouteLines<16384){++g3AirRouteLines;return 1;}
    if(g3AirRouteLines++==16384)fputs("DIAG ROMFS route trace overflow\n",stderr);
    g3AirRouteEnabled=0;
    return 0;
}
#endif
static romfs_img *rom;
static G3Blocks *romBlocks;
#if G3_PLAY_ASPECT
#include "TextureTrace.h"
static bool g3IsWad(const img_ent *e) {
    return e->nlen>4 && !strncasecmp((const char *)rom->names+e->name+e->nlen-4,".wad",4);
}
bool g3TraceWad(const void *entry,uint64_t offset,void *out,size_t size,char *name,size_t capacity) {
    const img_ent *e=entry;
    if (!e || !g3IsWad(e) || e->nlen>=capacity || size>INT_MAX) return false;
    // The image index is immutable. Serialize decoding with game reads,
    // without changing any file position or observing this diagnostic read.
    pthread_mutex_lock(&lock);
    uint64_t length=G3BlocksSize(romBlocks,e);
    bool ok=offset<=length && size<=length-offset &&
        G3BlocksRead(rom,romBlocks,e,out,size,offset)==(int64_t)size;
    pthread_mutex_unlock(&lock);
    if (!ok) return false;
    memcpy(name,rom->names+e->name,e->nlen);
    name[e->nlen]=0;
    return true;
}
#endif

int runtime_file_attach_romfs(const char *path) {
    if (rom) return -EBUSY;
    romfs_img *image=romfs_image_open_file(path);
    if (!image) return -errno;
    int64_t root=romfs_image_find(image,"romfs");
    if (root<0 || image->e[root].type || image->damaged) {
        romfs_image_close(image);
        return -EINVAL;
    }
    int status=G3BlocksOpen(image,&romBlocks);
    if (status) {
        romfs_image_close(image);
        return status;
    }
    image->root=(uint64_t)root;
    rom=image;
#if G3_AIR_OPENING_ROUTE_TRACE
    const char *trace=getenv("G3_AIR_OPENING_ROUTE_TRACE");
    g3AirRouteEnabled=trace && !strcmp(trace,"exact-positive-local-reads");
#endif
    return 0;
}
static const img_ent *image_lookup(const char *guest) {
    if (*guest=='/') guest+=!strncmp(guest,"/app0",5) ? 5 : 8;
    int64_t k=romfs_image_find(rom,guest);
    return k<0 ? NULL : rom->e+k;
}
static int image_stat(const img_ent *entry,GuestStat *out) {
    if (!out) return -EFAULT;
    if (!entry) return -ENOENT;
    *out=(GuestStat){.ino=(uint32_t)(entry-rom->e+1),.mode=entry->type ? 0100444 : 0040555,
                     .nlink=1,.size=entry->type ? (int64_t)G3BlocksSize(romBlocks,entry) : 0,.blksize=4096};
    out->blocks=((uint64_t)out->size+511)/512;
    return 0;
}
static Listing *image_list(const img_ent *dir) {
    Listing *l=calloc(1,sizeof(*l));
    if (!l || !dir->b) return l;
    size_t bytes=0;
    for (uint64_t i=0;i<dir->b;++i) bytes+=rom->e[dir->a+i].nlen+1;
    l->names=malloc(bytes);
    l->types=malloc(dir->b);
    l->offsets=calloc(dir->b,sizeof(size_t));
    if (!l->names || !l->types || !l->offsets) { free_listing(l); return NULL; }
    size_t off=0;
    for (uint64_t i=0;i<dir->b;++i) {
        const img_ent *e=rom->e+dir->a+i;
        l->types[i]=e->type ? 8 : 4;
        l->offsets[i]=off;
        memcpy(l->names+off,rom->names+e->name,e->nlen);
        off+=e->nlen;
        l->names[off++]=0;
    }
    l->count=dir->b;
    return l;
}
static int image_open(const char *guest,int flags) {
    const img_ent *e=image_lookup(guest);
    if (!e) return -ENOENT;
    if ((flags&0x20000) && e->type) return -ENOTDIR;
    Listing *dir=e->type ? NULL : image_list(e);
    if (!e->type && !dir) return -ENOMEM;
    pthread_mutex_lock(&lock);
    int fd=3;
    while (fd<MAX_FILES && files[fd].used) ++fd;
    if (fd==MAX_FILES) { pthread_mutex_unlock(&lock); free_listing(dir); return -EMFILE; }
    files[fd]=(File){.used=1,.host=-1,.entry=e,.dir=dir};
#if G3_AIR_OPENING_ROUTE_TRACE
    const char *member=e->type && g3AirRouteEnabled ? g3AirRouteMember(guest):NULL;
    if(member && g3AirRouteAdmit()) {
        snprintf(files[fd].path,sizeof(files[fd].path),"%s",member);
        fprintf(stderr,"DIAG ROMFS lookup /%s: found\n",member);
    }
#endif
    ++opens;
    pthread_mutex_unlock(&lock);
#ifdef G3_IOS_FIRST_BATTLE
    if (e->type) g3FirstBattleDidOpenMovie(guest);
#endif
    return fd;
}
static int64_t image_read(int fd,void *buffer,uint64_t size,int64_t offset,int advance) {
    pthread_mutex_lock(&lock);
    File *f=get(fd);
    int64_t n=-EBADF;
    if (f && f->entry) {
        const img_ent *e=f->entry;
        uint64_t length=G3BlocksSize(romBlocks,e);
        if (advance) offset=(int64_t)f->position;
        if (f->dir) n=-EISDIR;
        else if (offset<0) n=-EINVAL;
        else if (!size || (uint64_t)offset>=length) n=0;
        else if (!buffer) n=-EFAULT;
        else {
            if (size>length-offset) size=length-offset;
            if (size>INT_MAX) size=INT_MAX;
            touch_for_write(buffer,size);
            n=G3BlocksRead(rom,romBlocks,e,buffer,size,(uint64_t)offset);
            if (n>=0) {
#if G3_PLAY_ASPECT
                if (n && atomic_load_explicit(&g3TraceActive,memory_order_relaxed))
                    g3TraceRead(g3IsWad(e) ? e : NULL,(uintptr_t)buffer,n,offset);
#endif
#if G3_AIR_OPENING_ROUTE_TRACE
                if(n>0 && f->path[0] && g3AirRouteAdmit())
                    fprintf(stderr,"DIAG ROMFS read %s offset=%llu result=%llu logical=%llu\n",f->path,
                            (unsigned long long)offset,(unsigned long long)n,(unsigned long long)length);
#endif
                if (advance) f->position+=(size_t)n;
                __atomic_add_fetch(&reads,1,__ATOMIC_RELAXED);
                __atomic_add_fetch(&bytes_read,(uint64_t)n,__ATOMIC_RELAXED);
            }
        }
    }
    pthread_mutex_unlock(&lock);
    return n;
}
static int64_t image_seek(int fd,int64_t offset,int whence) {
    pthread_mutex_lock(&lock);
    File *f=get(fd);
    int64_t pos=-EBADF;
    if (f && f->entry) {
        int64_t base=whence==SEEK_CUR ? (int64_t)f->position :
                     whence==SEEK_END ? (int64_t)G3BlocksSize(romBlocks,f->entry) : 0;
        if (__builtin_add_overflow(base,offset,&pos) || pos<0) pos=-EINVAL;
        else f->position=(size_t)pos;
    }
    pthread_mutex_unlock(&lock);
    return pos;
}
