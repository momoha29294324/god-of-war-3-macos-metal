// SPDX-License-Identifier: GPL-2.0-or-later
#include "Blocks.h"
#include <compression.h>
#include <zlib.h>

/* G3LZFS01 is little-endian. All three tables start at 8-byte boundaries. */
typedef struct {
    char magic[8];
    uint32_t blockSize, files;
    uint64_t chunks, bytes;
} BlockHeader;
typedef struct {
    uint64_t base, length;
    uint32_t first, count;
} BlockFile;
typedef struct {
    uint64_t offset;
    uint32_t stored, crc;
} BlockChunk;
_Static_assert(sizeof(BlockHeader) == 32 && sizeof(BlockFile) == 24 &&
               sizeof(BlockChunk) == 16, "G3LZFS01 layout");

enum { CACHE_SLOTS = 8 };  // 4 MiB of decoded data, allocated on demand.
typedef struct {
    uint64_t age;
    uint32_t chunk;
    unsigned char *data;
} CacheSlot;

struct G3Blocks {
    romfs_img *image;
    size_t tableSize;
    BlockHeader *header;
    const BlockFile **byEntry;
    const BlockChunk *chunks;
    unsigned char *input;
    void *scratch;
    uint64_t clock;
    CacheSlot slots[CACHE_SLOTS];
};

void G3BlocksClose(G3Blocks *b) {
    if (!b) return;
    for (unsigned i = 0; i < CACHE_SLOTS; ++i) free(b->slots[i].data);
    free(b->input);
    free(b->scratch);
    free(b->byEntry);
    free(b->header);
    free(b);
}

const void *G3BlocksTable(const G3Blocks *b, size_t *size) {
    *size = b ? b->tableSize : 0;
    return b ? b->header : NULL;
}

static int eligible(const romfs_img *image, const img_ent *e) {
    const char *end = image->names + e->name + e->nlen;
    return (e->nlen >= 4 && !memcmp(end - 4, ".WAD", 4)) ||
           (e->nlen >= 5 && !memcmp(end - 5, ".XVAG", 5));
}

/* The packer emits files in DM index order and covers each physical and
 * logical byte exactly once. Check the whole map before decoding any block. */
static int validate(G3Blocks *b) {
    const BlockHeader *h = b->header;
    const romfs_img *image = b->image;
    if (memcmp(h->magic, "G3LZFS01", 8) || h->blockSize != G3_BLOCK_SIZE ||
        !h->files || h->files > image->n || h->chunks > b->tableSize / sizeof(BlockChunk) ||
        sizeof(*h) + (uint64_t)h->files * sizeof(BlockFile) +
            h->chunks * sizeof(BlockChunk) != b->tableSize) return -EINVAL;
    const BlockFile *files = (const BlockFile *)(h + 1);
    b->chunks = (const BlockChunk *)(files + h->files);
    const int64_t shell = romfs_image_find(image, "romfs/EXEC/WAD/PS4_LE/SHELL.WAD");
    uint64_t cursor = 32, total = 0;
    uint32_t file = 0, chunk = 0;
    for (uint64_t i = 0; i < image->n; ++i) {
        const img_ent *e = image->e + i;
        if (!e->type) continue;
        if (e->a != cursor || e->b > INT64_MAX - cursor) return -EINVAL;
        cursor += e->b;
        if (!e->b) continue;  // Empty files can share the next file's offset.
        int canPack = (int64_t)i != shell && eligible(image, e);
        if (file == h->files || files[file].base != e->a) {
            if (canPack && e->b >= (128u << 10)) return -EINVAL;
            continue;
        }
        const BlockFile *f = files + file++;
        if (!canPack || f->length < (128u << 10) || f->length > INT64_MAX - total ||
            f->first != chunk || f->count > h->chunks - chunk ||
            f->count != (f->length - 1) / G3_BLOCK_SIZE + 1) return -EINVAL;
        uint64_t stored = 0, left = f->length;
        for (uint32_t j = 0; j < f->count; ++j) {
            const BlockChunk *c = b->chunks + chunk++;
            size_t n = left < G3_BLOCK_SIZE ? (size_t)left : G3_BLOCK_SIZE;
            if (c->offset != stored || !c->stored || c->stored > n ||
                c->stored > e->b - stored) return -EINVAL;
            stored += c->stored;
            left -= n;
        }
        if (stored != e->b || left) return -EINVAL;
        total += f->length;
        b->byEntry[i] = f;
    }
    struct stat st;
    if (fstat(image->fd, &st)) return -errno;
    if (file != h->files || chunk != h->chunks || total != h->bytes ||
        cursor + image->index_size != (uint64_t)st.st_size) return -EINVAL;
    return 0;
}

int G3BlocksOpen(romfs_img *image, G3Blocks **out) {
    if (!out) return -EINVAL;
    *out = NULL;
    if (!image || image->root || image->damaged || image->index_size > G3_BLOCK_INDEX_LIMIT)
        return -EINVAL;
    int64_t k = romfs_image_find(image, G3_BLOCK_INDEX);
    if (k < 0) return romfs_image_find(image, "g3") < 0 ? 0 : -EINVAL;
    const img_ent *entry = image->e + k;
    if (!entry->type || entry->b < sizeof(BlockHeader) || entry->b > G3_BLOCK_INDEX_LIMIT)
        return -EINVAL;
    G3Blocks *b = calloc(1, sizeof(*b));
    if (!b) return -ENOMEM;
    b->image = image;
    b->tableSize = (size_t)entry->b;
    b->header = malloc(b->tableSize);
    b->byEntry = calloc(image->n, sizeof(*b->byEntry));
    int status = -ENOMEM;
    if (b->header && b->byEntry) {
        status = romfs_image_read(image->fd, b->header, b->tableSize, (off_t)entry->a)
                     ? validate(b) : -EIO;
    }
    if (status) G3BlocksClose(b);
    else *out = b;
    return status;
}

uint64_t G3BlocksSize(const G3Blocks *b, const img_ent *entry) {
    const BlockFile *file = b ? b->byEntry[entry - b->image->e] : NULL;
    return file ? file->length : entry->b;
}

static int load(G3Blocks *b, const BlockFile *file, uint32_t part, const unsigned char **data) {
    uint32_t index = file->first + part;
    CacheSlot *slot = b->slots;
    for (unsigned i = 0; i < CACHE_SLOTS; ++i) {
        CacheSlot *s = b->slots + i;
        if (s->age && s->chunk == index) {
            s->age = ++b->clock;
            *data = s->data;
            return 0;
        }
        if (s->age < slot->age) slot = s;
    }
    slot->age = 0;  // An unsuccessful refill must not poison an older cache hit.
    if (!slot->data && !(slot->data = malloc(G3_BLOCK_SIZE + 1))) return -ENOMEM;
    const BlockChunk *c = b->chunks + index;
    uint64_t remaining = file->length - (uint64_t)part * G3_BLOCK_SIZE;
    size_t wanted = remaining < G3_BLOCK_SIZE ? (size_t)remaining : G3_BLOCK_SIZE;
    off_t start = (off_t)(file->base + c->offset);
    if (c->stored == wanted) {
        if (!romfs_image_read(b->image->fd, slot->data, wanted, start)) return -EIO;
    } else {
        if (!b->input && !(b->input = malloc(G3_BLOCK_SIZE))) return -ENOMEM;
        if (!b->scratch) {
            size_t n = compression_decode_scratch_buffer_size(COMPRESSION_LZFSE);
            if (n && !(b->scratch = malloc(n))) return -ENOMEM;
        }
        if (!romfs_image_read(b->image->fd, b->input, c->stored, start)) return -EIO;
        /* One extra byte distinguishes exact output from a truncated decode. */
        if (compression_decode_buffer(slot->data, wanted + 1, b->input, c->stored,
                                      b->scratch, COMPRESSION_LZFSE) != wanted) return -EIO;
    }
    if ((uint32_t)crc32(0, slot->data, (uInt)wanted) != c->crc) return -EIO;
    slot->chunk = index;
    slot->age = ++b->clock;
    *data = slot->data;
    return 0;
}

ssize_t G3BlocksRead(romfs_img *image, G3Blocks *b, const img_ent *entry,
                     void *dst, size_t size, uint64_t offset) {
    if (!image || !entry || (b && image != b->image)) return -EINVAL;
    if (!entry->type) return -EISDIR;
    const BlockFile *file = b ? b->byEntry[entry - image->e] : NULL;
    uint64_t length = file ? file->length : entry->b;
    if (offset >= length || !size) return 0;
    if (!dst) return -EFAULT;
    if (size > length - offset) size = (size_t)(length - offset);
    if (size > SSIZE_MAX) return -EINVAL;
    if (!file) return romfs_image_read(image->fd, dst, size, (off_t)(entry->a + offset))
                      ? (ssize_t)size : -EIO;
    size_t copied = 0;
    while (copied < size) {
        uint32_t part = (uint32_t)(offset / G3_BLOCK_SIZE);
        size_t within = offset % G3_BLOCK_SIZE;
        size_t n = G3_BLOCK_SIZE - within;
        if (n > size - copied) n = size - copied;
        const unsigned char *data;
        int status = load(b, file, part, &data);
        if (status) return status;
        memcpy((unsigned char *)dst + copied, data + within, n);
        copied += n;
        offset += n;
    }
    return (ssize_t)copied;
}
