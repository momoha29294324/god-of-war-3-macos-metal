// SPDX-License-Identifier: GPL-2.0-or-later
// Companion to the device-local PSO archive. All integers little endian;
// never persist guest pointers, current descriptors, slot numbers or tokens.
#pragma once
#include <CommonCrypto/CommonDigest.h>
#include <TargetConditionals.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef struct {
    uint64_t program;
    bool vertex;
    const uint8_t *codeSHA;
    uint32_t codeBytes;
    const uint8_t *blob;
    size_t blobBytes;
    const char *source;
    size_t sourceBytes;
} G3LiveRecordView;
enum { G3LiveRecordHeader = 64, G3LiveRecordDigest = 32, G3LiveRecordPartLimit = 1 << 18,
       G3LiveRecordFileLimit = 1 << 18,
#if TARGET_OS_OSX
       G3LiveRecordMemoryLimit = 192 << 20 };
#else
       G3LiveRecordMemoryLimit = 8 << 20 };
#endif
static inline uint32_t g3LiveLE32(const uint8_t *p) {
    return p[0] | ((uint32_t)p[1]<<8) | ((uint32_t)p[2]<<16) | ((uint32_t)p[3]<<24);
}
static inline bool g3ParseLiveRecord(const void *data,size_t size,G3LiveRecordView *out) {
    const uint8_t *p=(const uint8_t *)data;
    if (!out) return false;
    memset(out,0,sizeof(*out));
    if (!p || size<G3LiveRecordHeader+G3LiveRecordDigest || size>G3LiveRecordFileLimit ||
        memcmp(p,"G3LREC01",8)) return false;
    uint64_t program=g3LiveLE32(p+8)|((uint64_t)g3LiveLE32(p+12)<<32);
    uint32_t stage=g3LiveLE32(p+16), n=g3LiveLE32(p+20), b=g3LiveLE32(p+24), s=g3LiveLE32(p+28);
    if (!program || stage>1 || n<8 || n>65536 || (n&3) || b<4 || b>G3LiveRecordPartLimit ||
        !s || s>G3LiveRecordPartLimit || size!=G3LiveRecordHeader+(size_t)b+s+G3LiveRecordDigest ||
        memcmp(p+G3LiveRecordHeader,"GCNS",4) || memchr(p+G3LiveRecordHeader+b,0,s)) return false;
    uint8_t digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(p,(CC_LONG)(size-G3LiveRecordDigest),digest);
    if (memcmp(digest,p+size-G3LiveRecordDigest,sizeof(digest))) return false;
    out->program=program; out->vertex=stage!=0; out->codeSHA=p+32; out->codeBytes=n;
    out->blob=p+G3LiveRecordHeader; out->blobBytes=b;
    out->source=(const char *)(out->blob+b); out->sourceBytes=s;
    return true;
}
