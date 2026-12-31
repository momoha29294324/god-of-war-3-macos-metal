// SPDX-License-Identifier: GPL-2.0-or-later
#import "Volumes.h"
#import <CommonCrypto/CommonDigest.h>
#include "Blocks.h"
#include "GuestAux.h"
#include "PsoLimits.h"

static NSData *digest(NSData *bytes) {
    if (!bytes || bytes.length > UINT32_MAX) return nil;
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(bytes.bytes, (CC_LONG)bytes.length, hash);
    return [NSData dataWithBytes:hash length:sizeof(hash)];
}

static NSData *readEntry(romfs_img *image, const char *name, uint64_t limit) {
    int64_t k = romfs_image_find(image, name);
    if (k < 0) return nil;
    const img_ent *entry = image->e + k;
    if (!entry->type || !entry->b || entry->b > limit) return nil;
    NSMutableData *bytes = [NSMutableData dataWithLength:entry->b];
    return romfs_image_read(image->fd, bytes.mutableBytes, entry->b, entry->a) ? bytes : nil;
}

static romfs_img *mountImage(NSURL *url, NSDictionary *pins, BOOL dataOnly) {
    /* Bound index allocation before passing the image to TouchNX. */
    if (!dataOnly && (![pins isKindOfClass:NSDictionary.class] ||
        ![pins[@"bytes"] isKindOfClass:NSNumber.class] ||
        ![pins[@"index"] isKindOfClass:NSData.class])) return NULL;
    int fd = open(url.fileSystemRepresentation, O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd < 0) return NULL;
    uint64_t header[4];
    struct stat st;
    BOOL ok = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
              (dataOnly || st.st_size == [pins[@"bytes"] longLongValue]) &&
              romfs_image_read(fd, header, sizeof(header), 0) &&
              !memcmp(header, "DMROMFS1", 8) && header[3] && header[3]<=header[2]/24 && header[2] <= G3_BLOCK_INDEX_LIMIT &&
              header[2] <= (uint64_t)st.st_size && header[1] == (uint64_t)st.st_size - header[2];
    close(fd);
    if (!ok) return NULL;
    romfs_img *m = romfs_image_open_file(url.fileSystemRepresentation);
    if (!m) return NULL;
    NSData *index = [NSData dataWithBytesNoCopy:m->e length:m->index_size freeWhenDone:NO];
    if (m->damaged || m->inode != (uint64_t)st.st_ino || m->device != (uint64_t)st.st_dev ||
        (!dataOnly && ![digest(index) isEqual:pins[@"index"]])) {
        romfs_image_close(m);
        return NULL;
    }
    return m;
}

static NSString *fingerprint(romfs_img *gpu) {
    NSData *stamp=readEntry(gpu,"graphics/fingerprint.txt",65);
    if (stamp.length!=65) return nil;
    const uint8_t *p=stamp.bytes;
    for (NSUInteger n=0;n<64;n++)
        if (!((p[n]>='0' && p[n]<='9') || (p[n]>='a' && p[n]<='f'))) return nil;
    if (p[64]!='\n') return nil;
    return [[NSString alloc] initWithBytes:p length:64 encoding:NSASCIIStringEncoding];
}

NSString *G3ShaderFingerprint(NSURL *graphics) {
    if (!graphics) return nil;
    romfs_img *gpu=mountImage(graphics,nil,YES);
    if (!gpu) return nil;
    NSString *number=fingerprint(gpu);
    romfs_image_close(gpu);
    return number;
}

// Pin the complete external payload, including recipes not individually
// represented in Pair.plist. Use the mounted descriptor, never reopen a path.
static NSData *wholeShaderImage(romfs_img *gpu,uint64_t length) {
    if(!length || length>(8ull<<30)) return nil;
    NSMutableData *block=[NSMutableData dataWithLength:256<<10];
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    for (uint64_t offset=0;offset<length;) {
        size_t size=(size_t)MIN(length-offset,block.length);
        if (!romfs_image_read(gpu->fd,block.mutableBytes,size,offset)) return nil;
        CC_SHA256_Update(&ctx,block.bytes,(CC_LONG)size);
        offset+=size;
    }
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256_Final(hash,&ctx);
    return [NSData dataWithBytes:hash length:sizeof(hash)];
}
static BOOL pairedShaderImage(romfs_img *gpu,NSDictionary *pins) {
    return [fingerprint(gpu) isEqual:pins[@"seed_fingerprint"]] &&
        [wholeShaderImage(gpu,[pins[@"shaders"][@"bytes"] unsignedLongLongValue]) isEqual:pins[@"shader_image_sha256"]];
}
NSData *G3GraphicsImageSHA256(NSURL *url) {
    romfs_img *gpu=mountImage(url,nil,YES);
    if(!gpu)return nil;
    struct stat st;
    NSData *hash=fstat(gpu->fd,&st)==0 && st.st_size>0 ? wholeShaderImage(gpu,(uint64_t)st.st_size) : nil;
    romfs_image_close(gpu);
    return hash;
}

static BOOL exactHeader(romfs_img *gpu,NSDictionary *shader) {
    if (![shader isKindOfClass:NSDictionary.class] || ![shader[@"bytes"] isKindOfClass:NSNumber.class] ||
        ![shader[@"index"] isKindOfClass:NSData.class] || [shader[@"index"] length]!=32) return NO;
    struct stat st;
    return fstat(gpu->fd,&st)==0 && st.st_size==[shader[@"bytes"] longLongValue] &&
        [digest([NSData dataWithBytesNoCopy:gpu->e length:gpu->index_size freeWhenDone:NO]) isEqual:shader[@"index"]];
}

// A legacy alias is an exact, independently generated signed set of image
// pins. Never accept a look-alike color bank or reinterpret the short label.
static NSDictionary *legacyGraphics(NSDictionary *pins) {
    if (!pins[@"bundled_pso"]) return nil;
    id old=pins[@"legacy_graphics"];
    if (![old isKindOfClass:NSDictionary.class] || [old count]!=3 ||
        ![old[@"shaders"] isKindOfClass:NSDictionary.class] ||
        ![old[@"shader_image_sha256"] isKindOfClass:NSData.class] || [old[@"shader_image_sha256"] length]!=32 ||
        ![old[@"seed"] isKindOfClass:NSData.class] || [old[@"seed"] length]!=32) return nil;
    return old;
}

static NSDictionary *pinsForGraphics(romfs_img *gpu,NSDictionary *pins) {
    if (exactHeader(gpu,pins[@"shaders"])) return pins;
    NSDictionary *old=legacyGraphics(pins);
    if (!old || !exactHeader(gpu,old[@"shaders"])) return nil;
    id trust=pins[@"graphics_integrity"];
    if (![trust isKindOfClass:NSDictionary.class] || ![trust[@"seed"] isEqual:[NSData data]]) return nil;
    NSMutableDictionary *legacy=[pins mutableCopy];
    NSMutableDictionary *legacyTrust=[trust mutableCopy];
    legacyTrust[@"seed"]=old[@"seed"];
    legacy[@"graphics_integrity"]=legacyTrust;
    legacy[@"shaders"]=old[@"shaders"];
    legacy[@"shader_image_sha256"]=old[@"shader_image_sha256"];
    return legacy;
}

G3VolumeKind G3ProbeVolume(NSURL *url, NSDictionary *pins) {
    if(!url.isFileURL) return G3VolumeUnknown;
    romfs_img *image=mountImage(url,nil,YES);
    if(!image) return G3VolumeUnknown;
    const BOOL graphics=romfs_image_find(image,"graphics/fingerprint.txt")>=0 ||
        romfs_image_find(image,"graphics/guest.json")>=0 ||
        romfs_image_find(image,"graphics/native.plist")>=0 ||
        romfs_image_find(image,"graphics/guest.metallib")>=0;
    int64_t wad=romfs_image_find(image,"romfs/EXEC/WAD/PS4_LE/SHELL.WAD");
    const BOOL game=wad>=0 && image->e[wad].type && image->e[wad].b>=16;
    G3VolumeKind kind=G3VolumeUnknown;
    if(graphics && !game) {
        kind=G3VolumeGraphics;
        if (pinsForGraphics(image,pins) && [fingerprint(image) isEqual:pins[@"seed_fingerprint"]])
            kind=G3VolumeMatchingGraphics;
    } else if(game && !graphics) {
        kind=G3VolumeGame;
    }
    romfs_image_close(image);
    return kind;
}

static BOOL hashField(id value,BOOL allowEmpty) {
    return [value isKindOfClass:NSData.class] &&
        ([value length]==32 || (allowEmpty && ![value length]));
}
static NSDictionary *integrity(NSDictionary *pins) {
    id trust=pins[@"graphics_integrity"];
    if(![trust isKindOfClass:NSDictionary.class] || [trust count]!=4 ||
       ![trust[@"version"] isEqual:@1] || ![trust[@"recipes"] isKindOfClass:NSDictionary.class] ||
       [trust[@"recipes"] count]>100000 || !hashField(trust[@"seed"],YES) ||
       !hashField(trust[@"prebake_index"],YES)) return nil;
    for(id name in trust[@"recipes"])
        if(![name isKindOfClass:NSString.class] || !hashField(trust[@"recipes"][name],NO)) return nil;
    return trust;
}
static BOOL requiredMember(romfs_img *gpu,const char *name,uint64_t limit,NSData *expected,NSData **value) {
    int64_t at=romfs_image_find(gpu,name);
    if(!expected.length) return at<0;
    NSData *member=readEntry(gpu,name,limit);
    if(![digest(member) isEqual:expected]) return NO;
    if(value) *value=member;
    return YES;
}
static BOOL pairCandidate(romfs_img *gpu,NSDictionary *pins,NSDictionary *trust,NSData **seed) {
    if(![fingerprint(gpu) isEqual:pins[@"seed_fingerprint"]]) return NO;
    if(!pins[@"graphics_integrity"]) return YES; // legacy full scan runs once, at launch
    return trust && requiredMember(gpu,"graphics/pso_manifest.tsv",G3MaxManifest,trust[@"seed"],seed) &&
        ((romfs_image_find(gpu,"graphics/prebake.bin")>=0)==([trust[@"prebake_index"] length]==32));
}
static BOOL sameOpenedFile(const struct stat *a,const struct stat *b) {
    return a->st_dev==b->st_dev && a->st_ino==b->st_ino && a->st_size==b->st_size &&
        a->st_mtimespec.tv_sec==b->st_mtimespec.tv_sec && a->st_mtimespec.tv_nsec==b->st_mtimespec.tv_nsec &&
        a->st_ctimespec.tv_sec==b->st_ctimespec.tv_sec && a->st_ctimespec.tv_nsec==b->st_ctimespec.tv_nsec;
}
static NSData *legacyPrebakeIndex(romfs_img *gpu,const img_ent *entry) {
    struct { char magic[8]; unsigned char stamp[32]; uint32_t routes,objects; } head;
    if(entry->b<sizeof(head) || !romfs_image_read(gpu->fd,&head,sizeof(head),entry->a) ||
       memcmp(head.magic,"G3PREB01",8) || !head.objects || head.objects>head.routes || head.routes>(1u<<20))
        return nil;
    uint64_t size=sizeof(head)+(uint64_t)head.routes*16+(uint64_t)head.objects*136;
    if(size>entry->b || size>(32u<<20))return nil;
    NSMutableData *prefix=[NSMutableData dataWithLength:(NSUInteger)size];
    if(!romfs_image_read(gpu->fd,prefix.mutableBytes,size,entry->a))return nil;
    return digest(prefix);
}

BOOL G3VerifyGraphicsCandidate(NSURL *url,NSDictionary *pins) {
    romfs_img *gpu=mountImage(url,nil,YES);
    if(!gpu)return NO;
    NSDictionary *matched=pinsForGraphics(gpu,pins);
    BOOL ok=matched && pairCandidate(gpu,matched,integrity(matched),NULL);
    romfs_image_close(gpu);
    return ok;
}

static NSData *signedBundleSeed(NSURL *directory,NSDictionary *pins) {
    id spec=pins[@"bundled_pso"];
    NSString *shader=pins[@"shader_id"];
    if (!directory.isFileURL || ![spec isKindOfClass:NSDictionary.class] || [spec count]!=3 ||
        ![spec[@"version"] isEqual:@1] || ![spec[@"bytes"] isKindOfClass:NSNumber.class] ||
        !hashField(spec[@"sha256"],NO) || ![shader isKindOfClass:NSString.class] || shader.length!=64) return nil;
    const uint64_t size=[spec[@"bytes"] unsignedLongLongValue];
    if (!size || size>G3MaxManifest) return nil;
    NSURL *path=[directory URLByAppendingPathComponent:@"pso_manifest.tsv"];
    int fd=open(path.fileSystemRepresentation,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return nil;
    struct stat st;
    BOOL ok=fstat(fd,&st)==0 && S_ISREG(st.st_mode) && (uint64_t)st.st_size==size;
    NSMutableData *data=ok ? [NSMutableData dataWithLength:(NSUInteger)size] : nil;
    if (ok) ok=romfs_image_read(fd,data.mutableBytes,(NSUInteger)size,0);
    close(fd);
    NSData *header=[[NSString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",shader]
        dataUsingEncoding:NSASCIIStringEncoding];
    return ok && header.length && size>=header.length && !memcmp(data.bytes,header.bytes,header.length) &&
        [digest(data) isEqual:spec[@"sha256"]] ? data : nil;
}

// A play build accepts a replacement game volume without comparing a
// build-time directory, region or content fingerprint. Keep the bounds and
// seek table checks necessary to read a DMROMFS1 stream safely.
static NSData *gameArt(NSURL *game, NSDictionary *pins, BOOL *part, BOOL *compact, unsigned *movieMask, NSString **problem) {
    BOOL play = [pins[@"play"] boolValue];
    romfs_img *rom = mountImage(game, pins[@"romfs"], play);
    BOOL packed = !rom;
    if (packed && !play) rom = mountImage(game, pins[@"compact"], NO);
    if (!rom) {
        *problem = play ? @"无法读取游戏镜像，请选择 DMROMFS1 格式的 .img 文件。" :
            [pins[@"part"] boolValue] ? @"rom-part.img 不完整或与测试版本不匹配" : @"romfs.img 不完整或与当前版本不匹配";
        return nil;
    }
    G3Blocks *blocks = NULL;
    BOOL valid = G3BlocksOpen(rom, &blocks) == 0;
    if (play) {
        packed = blocks != NULL;
        *part = romfs_image_find(rom,"romfs/eboot.bin") >= 0 ||
                romfs_image_find(rom,"romfs/sce_module") >= 0;
    } else {
        *part = [pins[@"part"] boolValue];
        valid = valid && packed == (blocks != NULL);
        if (valid && packed) {
            size_t length;
            const void *data = G3BlocksTable(blocks, &length);
            NSData *table = [NSData dataWithBytesNoCopy:(void *)data length:length freeWhenDone:NO];
            valid = [digest(table) isEqual:pins[@"compact"][@"table"]];
        }
    }
    G3BlocksClose(blocks);
    if (!valid) {
        romfs_image_close(rom);
        *problem = play ? @"无法读取镜像的分块索引。" : @"romfs.img 分块索引与当前版本不匹配";
        return nil;
    }
    *compact = packed;
#ifdef G3_IOS_FIRST_BATTLE
    int64_t credits=romfs_image_find(rom,"romfs/EXEC/CINEMATICS/OPENINGCREDITS.BSF");
    int64_t intro=romfs_image_find(rom,"romfs/EXEC/CINEMATICS/OPENINGINT.BSF");
    static const unsigned char openingIndex[]={0x13,0x8a,0x64,0xd2,0x97,0xd0,0x8c,0x92,0x45,0xac,0xa1,0xbe,0xdb,0x94,0xb9,0x99,0x57,0x52,0xd4,0xab,0xc5,0xc3,0xae,0x50,0x7d,0x35,0xfc,0x91,0xb1,0xc4,0x7f,0xc0};
    NSData *index=[NSData dataWithBytesNoCopy:rom->e length:rom->index_size freeWhenDone:NO];
    BOOL pinnedOpening=*part && packed && [digest(index) isEqual:[NSData dataWithBytes:openingIndex length:sizeof(openingIndex)]];
    *movieMask=(pinnedOpening ? 4u : 0u) | (credits>=0 && rom->e[credits].type ? 1u : 0u) |
               (intro>=0 && rom->e[intro].type ? 2u : 0u);
#else
    (void)movieMask;
#endif
    NSData *art = readEntry(rom, "romfs/sce_sys/pic1.png", 16 << 20);
    int64_t wad = romfs_image_find(rom, "romfs/EXEC/WAD/PS4_LE/SHELL.WAD");
    valid = wad >= 0 && rom->e[wad].type && rom->e[wad].b >= 16;
    if (!play) {
        NSData *sfo = readEntry(rom, "romfs/sce_sys/param.sfo", 65536);
        unsigned char first[4096];
        valid = valid && [digest(sfo) isEqual:pins[@"sfo"]] && [digest(art) isEqual:pins[@"art"]] &&
            rom->e[wad].b >= sizeof(first) &&
            romfs_image_read(rom->fd,first,sizeof(first),rom->e[wad].a) &&
            [digest([NSData dataWithBytes:first length:sizeof(first)]) isEqual:pins[@"shell"]];
    }
    romfs_image_close(rom);
    if (!valid) {
        *problem = play ? @"无法读取游戏启动文件 SHELL.WAD" : @"游戏资源校验失败，请使用 CUSA01740 镜像";
        return nil;
    }
    return art ?: [NSData data];
}

NSDictionary *G3ReadVolumesWithBundle(NSURL *game, NSURL *graphics, NSDictionary *pins,
                                      NSURL *bundleGame, NSString **problem) {
    BOOL part=NO, compact=NO;
    unsigned movieMask=0;
    NSData *art = gameArt(game,pins,&part,&compact,&movieMask,problem);
    if (!art) return nil;
    romfs_img *gpu = mountImage(graphics,nil,YES);
    NSDictionary *samePair=gpu ? pinsForGraphics(gpu,pins) : nil;
    if (!samePair) {
        if (gpu) romfs_image_close(gpu);
        *problem=@"shaders.img 不完整或与当前版本不匹配";
        return nil;
    }
    BOOL bundled=pins[@"bundled_pso"]!=nil;
    NSData *native=nil,*seed=nil;
    if (bundled) {
        seed=signedBundleSeed(bundleGame,pins);
        if (!seed) { romfs_image_close(gpu); *problem=@"应用内管线清单校验失败，请重新安装匹配的应用。"; return nil; }
    }
    NSData *cacheIdentity=legacyGraphics(pins)[@"shader_image_sha256"] ?: samePair[@"shader_image_sha256"];
    pins=samePair;
    NSDictionary *trust=integrity(pins);
    struct stat before={},after={};
    if(fstat(gpu->fd,&before)!=0) { romfs_image_close(gpu); *problem=@"无法检查着色器"; return nil; }
    NSDictionary *prebake=nil;
    if ([pins[@"play"] boolValue]) {
        if (pairCandidate(gpu,pins,trust,bundled ? NULL : &seed) && (trust || pairedShaderImage(gpu,pins)))
            native=readEntry(gpu,"graphics/native.plist",512ull<<20);
        if (!native || ![digest(native) isEqual:pins[@"native"]]) {
            romfs_image_close(gpu);
            *problem=@"shaders.img 校验失败，请选择与当前版本匹配的完整着色器";
            return nil;
        }
        if(!trust && !bundled) seed=readEntry(gpu,"graphics/pso_manifest.tsv",G3MaxManifest);
        // Keep the verified descriptor, not a mutable file name. Only the
        // route table is read at launch. GCN and Metal bytes are paged in
        // together on the first compatible draw.
        int64_t k=romfs_image_find(gpu,"graphics/prebake.bin");
        if (k>=0) {
            const img_ent *entry=gpu->e+k;
            uint64_t length=[pins[@"shaders"][@"bytes"] unsignedLongLongValue];
            int fd=(entry->type && entry->b && entry->a<=length && entry->b<=length-entry->a)
                ? dup(gpu->fd) : -1;
            if (fd<0) {
                romfs_image_close(gpu);
                *problem=@"无法读取预编译着色器索引";
                return nil;
            }
            NSData *indexHash=trust ? trust[@"prebake_index"] : legacyPrebakeIndex(gpu,entry);
            if(indexHash.length!=32) {
                close(fd);
                romfs_image_close(gpu);
                *problem=@"无法校验预编译着色器索引";
                return nil;
            }
            prebake=@{@"file":[[NSFileHandle alloc] initWithFileDescriptor:fd closeOnDealloc:YES],
                      @"offset":@(entry->a), @"length":@(entry->b),
                      @"indexHash":indexHash};
        }
    }
    NSData *lib = readEntry(gpu, "graphics/guest.metallib", 256 << 20);
    NSData *display = readEntry(gpu, "graphics/display.metallib", 2 << 20);
    NSData *programs = readEntry(gpu, "graphics/AssetIndex/programs.tsv", 64 << 20);
    NSData *meta = readEntry(gpu, "graphics/guest.json", 8 << 20);
    NSMutableDictionary *recipes = [NSMutableDictionary dictionary];
    if ([digest(meta) isEqual:pins[@"meta"]]) {
        NSDictionary *index = [NSJSONSerialization JSONObjectWithData:meta options:0 error:nil];
        for (NSDictionary *program in index[@"programs"]) {
            NSString *name = program[@"function"];
            if (![name hasPrefix:@"g3_"]) continue;
            NSString *path = [NSString stringWithFormat:@"graphics/ShaderCatalog/%@.recipe",[name substringFromIndex:3]];
            NSData *layout=nil;
            if(trust) {
                if(!requiredMember(gpu,path.UTF8String,16384,trust[@"recipes"][path.lastPathComponent],&layout)) {
                    romfs_image_close(gpu);
                    *problem=@"着色器绑定描述校验失败";
                    return nil;
                }
            } else layout=readEntry(gpu,path.UTF8String,16384);
            if (layout) recipes[name] = layout;
        }
    }
    const BOOL stable=fstat(gpu->fd,&after)==0 && sameOpenedFile(&before,&after);
    romfs_image_close(gpu);
    if(!stable) { *problem=@"校验时着色器发生变化，请重新选择"; return nil; }
    if (![digest(lib) isEqual:pins[@"library"]] || ![digest(display) isEqual:pins[@"display"]] ||
        ![digest(meta) isEqual:pins[@"meta"]] ||
        ![digest(programs) isEqual:pins[@"programs"]]) {
        *problem = @"着色器库校验失败，请重新复制 shaders.img";
        return nil;
    }
    NSDictionary *manifest = [NSJSONSerialization JSONObjectWithData:meta options:0 error:nil];
    if (![manifest[@"metal"] isEqual:@"4.0"] || ![manifest[@"minimum_os"] isEqual:@"26.0"] ||
        ![@[@"iphoneos",@"macosx"] containsObject:manifest[@"target"] ?: @""] ||
        ![@[@"CUSA01740",@"CUSA01623"] containsObject:manifest[@"title"] ?: @""] ||
        ![manifest[@"programs"] isKindOfClass:NSArray.class] || ![manifest[@"programs"] count]) {
        *problem = @"请选择适用于 iOS 26 的 Metal 4 镜像";
        return nil;
    }
    BOOL exactD2Bank=NO;
#ifdef G3_IOS_FIRST_BATTLE
    static const unsigned char expectedMeta[]={0xdf,0x2d,0x05,0x78,0x72,0x15,0x45,0x3a,0x4c,0x1c,0x46,0xb8,0xc6,0x10,0xb7,0x00,0x23,0x10,0x64,0xb9,0xc0,0xee,0x32,0x93,0x9c,0x60,0xef,0x53,0x74,0xaa,0xb9,0x3f};
    exactD2Bank=[pins[@"meta"] isEqual:[NSData dataWithBytes:expectedMeta length:sizeof(expectedMeta)]];
#endif
    NSDictionary *aux=pins[@"aux_layouts"];
    if (![aux isKindOfClass:NSDictionary.class] || ![aux[@"version"] isEqual:@(G3_AUX_VERSION)] ||
        ![aux[@"library"] isEqual:pins[@"library"]] || ![aux[@"guest"] isKindOfClass:NSDictionary.class] ||
        (native && (![aux[@"native"] isEqual:pins[@"native"]] ||
                    ![aux[@"supplement"] isKindOfClass:NSDictionary.class]))) {
        *problem=@"着色器常量布局缺失或版本不匹配，请重新打包应用";
        return nil;
    }
    NSDictionary *bindings=pins[@"resource_bindings"];
    if (native && recipes.count &&
        (![bindings isKindOfClass:NSDictionary.class] || ![bindings[@"version"] isEqual:@1] ||
         ![bindings[@"library"] isEqual:pins[@"library"]] || ![bindings[@"meta"] isEqual:pins[@"meta"]] ||
         ![bindings[@"native"] isEqual:pins[@"native"]] || ![bindings[@"layouts"] isKindOfClass:NSDictionary.class] ||
         ![bindings[@"fetches"] isKindOfClass:NSDictionary.class] || ![bindings[@"live"] isKindOfClass:NSArray.class])) {
        *problem=@"着色器资源绑定表缺失或版本不匹配，请重新打包应用";
        return nil;
    }
    return @{@"resourceBindings":bindings ?: @{}, @"auxLayouts":aux, @"pairedShaderIdentity":native ? cacheIdentity : [NSData data],
             @"psoSeed":seed ?: [NSData data], @"psoShaderID":native ? (pins[@"shader_id"] ?: @"") : @"",
             @"prebake":prebake ?: @{}, @"native":native ?: [NSData data], @"testD2ShaderBank":@(exactD2Bank),@"art":art, @"library":lib, @"display":display, @"compact":@(compact), @"part":@(part),
             @"programs":manifest[@"programs"], @"recipes":recipes, @"battleMovieMask":@(movieMask)};
}

NSDictionary *G3ReadVolumes(NSURL *game,NSURL *graphics,NSDictionary *pins,NSString **problem) {
    return G3ReadVolumesWithBundle(game,graphics,pins,nil,problem);
}

#if defined(G3_HOST_EOP_PROBE)
#import "FixedReplay.h"
NSData *g3FixedLibrary(NSURL *url) {
    const char *path=getenv("G3_FIXED_PAIR");
    if (!path) return nil;
    NSDictionary *pair=[NSDictionary dictionaryWithContentsOfURL:[NSURL fileURLWithPath:@(path)] error:NULL];
    romfs_img *image=mountImage(url,pair[@"shaders"],NO);
    if (!image) return nil;
    NSData *lib=readEntry(image,"graphics/guest.metallib",256<<20);
    romfs_image_close(image);
    return [digest(lib) isEqual:pair[@"library"]] ? lib : nil;
}
#endif
