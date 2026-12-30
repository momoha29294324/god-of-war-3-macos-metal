// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <dmromfs.h>

#define G3_BLOCK_INDEX "g3/lzfse.index"
#define G3_BLOCK_SIZE (512u << 10)
#define G3_BLOCK_INDEX_LIMIT (8u << 20)

typedef struct G3Blocks G3Blocks;

/* Attach before selecting the romfs/ root. A plain volume succeeds with *out
 * set to NULL. The caller keeps the borrowed image open and serializes reads. */
int G3BlocksOpen(romfs_img *image, G3Blocks **out);
void G3BlocksClose(G3Blocks *blocks);
const void *G3BlocksTable(const G3Blocks *blocks, size_t *size);
uint64_t G3BlocksSize(const G3Blocks *blocks, const img_ent *entry);
/* Bytes copied, 0 at EOF, or a negative errno. */
ssize_t G3BlocksRead(romfs_img *image, G3Blocks *blocks, const img_ent *entry,
                     void *dst, size_t size, uint64_t offset);
