# SPDX-License-Identifier: GPL-2.0-or-later
"""Reuse the scene's color grading table while its settings stay the same.

f_1e07a0 fills a 3D table from 224 bytes of settings and four integers. The
game asks for it again every picture. Its scratch areas (thread offsets
0x408ec0-0x408f30, palette 0x15c2110) have no other user, so an identical
request can only produce identical bytes. G3_GRADE_CACHE: 0 always computes,
verify computes and compares every reuse.
"""
import hashlib

UNIT = "recomp_0000f.c"
ENTRY = "void f_1e07a0(BbCpu *c) {"
SHA256 = "a3163a2c14fae8cb9d664ea4bc34e7f8276f0a009ab7896584299e45ec6f4137"
WRAPPER = r"""
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { G3GradeSlots=256, G3GradeSettings=224, G3GradeLargest=256<<10 };
typedef struct { uint8_t settings[G3GradeSettings]; uint32_t w,h,start,count; } G3GradeKey;
typedef struct { pthread_mutex_t lock; G3GradeKey key; uint8_t *table; uint32_t bytes; } G3GradeSlot;
static G3GradeSlot g3GradeSlots[G3GradeSlots];
static pthread_once_t g3GradeOnce=PTHREAD_ONCE_INIT;
static int g3GradeMode;
static _Atomic unsigned g3GradeHits,g3GradeMisses,g3GradeBad;
// Bytes 4-15 and 152-159 are never read by the original. They hold leftovers.
static void g3GradeRead(uint8_t *to,const uint8_t *from) {
    memcpy(to,from,G3GradeSettings);
    memset(to+4,0,12);
    memset(to+152,0,8);
}
static void g3GradeSetup(void) {
    const char *mode=getenv("G3_GRADE_CACHE");
    g3GradeMode=!mode ? 1 : !strcmp(mode,"0") ? 0 : !strcmp(mode,"verify") ? 2 : 1;
    for (unsigned i=0;i<G3GradeSlots;++i) pthread_mutex_init(&g3GradeSlots[i].lock,NULL);
}
__attribute__((visibility("hidden"))) void f_1e07a0(BbCpu *c) {
    pthread_once(&g3GradeOnce,g3GradeSetup);
    G3GradeKey key;
    key.w=(uint32_t)c->r[2]; key.h=(uint32_t)c->r[1]; key.start=(uint32_t)c->r[8]; key.count=(uint32_t)c->r[9];
    // The first real call takes the guest's one-time guard. Let it happen.
    if (!g3GradeMode || !key.w || !key.h || !key.count || key.w>64 || key.h>64 || key.count>64 ||
        !(rc_ld(rc->image_base+0x15c2170ull,1)&1)) { g3GradeCompute(c); return; }
    const uint32_t bytes=((key.w+3)&~3u)*key.h*key.count*4;
    if (bytes>G3GradeLargest) { g3GradeCompute(c); return; }
    const uint8_t *settings=(const uint8_t *)c->r[7];
    uint8_t *out=(uint8_t *)c->r[6];
    g3GradeRead(key.settings,settings);
    // One table is asked for as 32 slices. Give each its own place.
    uint64_t hash=0xcbf29ce484222325ull;
    const uint8_t *k=key.settings;
    for (unsigned i=0;i<G3GradeSettings;i+=8) { uint64_t v; memcpy(&v,k+i,8); hash=(hash^v)*0x100000001b3ull; hash^=hash>>29; }
    G3GradeSlot *slot=g3GradeSlots+((hash^hash>>32)%(G3GradeSlots/32)*32+key.start%32);
    pthread_mutex_lock(&slot->lock);
    const int hit=slot->table && slot->bytes==bytes && !memcmp(&slot->key,&key,sizeof key);
    if (hit && g3GradeMode==1) {
        memcpy(out,slot->table,bytes);
        pthread_mutex_unlock(&slot->lock);
        atomic_thread_fence(memory_order_seq_cst);
        c->rip=rc_lds(c->r[RSP],8); // plain return: the caller expects no value
        c->r[RSP]+=8;
        ++g3GradeHits;
        return;
    }
    pthread_mutex_unlock(&slot->lock);
    g3GradeCompute(c);
    pthread_mutex_lock(&slot->lock);
    if (hit && slot->table && slot->bytes==bytes && !memcmp(&slot->key,&key,sizeof key)) {
        if (memcmp(out,slot->table,bytes)) ++g3GradeBad;
        ++g3GradeHits;
    } else {
        ++g3GradeMisses;
        // Settings edited during the work would not match this table.
        uint8_t now[G3GradeSettings];
        g3GradeRead(now,settings);
        if (!memcmp(key.settings,now,G3GradeSettings)) {
            if (slot->bytes<bytes || !slot->table) { free(slot->table); slot->table=malloc(bytes); }
            if (slot->table) { memcpy(slot->table,out,bytes); slot->bytes=bytes; slot->key=key; }
        }
    }
    pthread_mutex_unlock(&slot->lock);
    if (g3GradeMode==2 && !((g3GradeHits+g3GradeMisses)%4096))
        printf("grade-table reused=%u computed=%u different=%u last=%ux%u start=%u count=%u\n",
               g3GradeHits,g3GradeMisses,g3GradeBad,key.w,key.h,key.start,key.count);
}
"""


def bind(source):
    if source.count(ENTRY) != 1:
        return source  # another executable: keep the original
    start = source.index(ENTRY)
    end = source.index("\n}", start) + 2
    if hashlib.sha256(source[start:end].encode()).hexdigest() != SHA256:
        raise ValueError("Unqualified color grading table")
    line = source.rindex("\n", 0, start) + 1
    body = source[start:end].replace(ENTRY, "static __attribute__((noinline)) void g3GradeCompute(BbCpu *c) {")
    return source[:line] + "#include <stdatomic.h>\n" + body + WRAPPER + source[end:]


def bind_sources(sources, destination):
    unit, = (path for path in sources if path.name == UNIT)
    destination.mkdir(exist_ok=True)
    path = destination / UNIT
    path.write_text(bind(unit.read_text()))
    return [path if item == unit else item for item in sources]
