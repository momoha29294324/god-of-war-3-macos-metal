// SPDX-License-Identifier: GPL-2.0-or-later
/* Exercise the production guest API against an uncompressed reference image. */
#define GOW3_HOST_COMPONENT_TEST 1
#define GOW3_IOS 1
#include "../src/runtime_file.c"
#include <assert.h>

static int32_t guest_errno;
int32_t *runtime_errno(void) { return &guest_errno; }
int32_t runtime_guest_errno(int e) { return e; }
uintptr_t runtime_lookup(const RuntimeExport *table, size_t n, const char *name) {
    for (size_t i = 0; i < n; ++i)
        if (!strcmp(table[i].name, name)) return (uintptr_t)table[i].function;
    return 0;
}

static unsigned char expected[2 * G3_BLOCK_SIZE + 37], got[sizeof(expected)];
static unsigned comparisons, crossings;

static void compare(romfs_img *original, const img_ent *entry, int fd, uint64_t off, size_t count) {
    assert(count <= sizeof(got));
    size_t n = off < entry->b ? entry->b - off : 0;
    if (n > count) n = count;
    if (n) assert(romfs_image_read(original->fd, expected, n, entry->a + off));
    int64_t pos = runtime_file_lseek(fd, 0, SEEK_CUR);
    assert(runtime_file_pread(fd, got, count, off) == (int64_t)n);
    assert(!memcmp(expected, got, n) && runtime_file_lseek(fd, 0, SEEK_CUR) == pos);
    assert(runtime_file_lseek(fd, off, SEEK_SET) == (int64_t)off);
    assert(runtime_file_read(fd, got, count) == (int64_t)n);
    assert(!memcmp(expected, got, n) && runtime_file_lseek(fd, 0, SEEK_CUR) == (int64_t)(off + n));
    ++comparisons;
    if (n && off / G3_BLOCK_SIZE != (off + n - 1) / G3_BLOCK_SIZE) ++crossings;
}

static void exercise(romfs_img *original, const char *name, int sample) {
    char path[1024];
    assert(snprintf(path, sizeof(path), "romfs/%s", name) < (int)sizeof(path));
    int64_t k = romfs_image_find(original, path);
    assert(k >= 0 && original->e[k].type);
    const img_ent *entry = original->e + k;
    uint64_t n = entry->b;
    assert(snprintf(path, sizeof(path), "/app0/%s", name) < (int)sizeof(path));
    int fd = (int)runtime_file_open(path, 0, 0);
    assert(fd >= 3 && runtime_file_open(path, 2, 0) == -EROFS);
    GuestStat info;
    assert(!runtime_file_stat(path, &info) && info.size == (int64_t)n);
    assert(!runtime_file_fstat(fd, &info) && info.size == (int64_t)n && info.blocks == (int64_t)((n+511)/512));
    assert(runtime_file_lseek(fd, 0, SEEK_END) == (int64_t)n);
    assert(runtime_file_read(fd, got, sizeof(got)) == 0);
    assert(runtime_file_lseek(fd, -(int64_t)n, SEEK_CUR) == 0);
    assert(runtime_file_lseek(fd, -1, SEEK_CUR) == -EINVAL);
    assert(runtime_file_lseek(fd, -1 - (int64_t)n, SEEK_END) == -EINVAL);
    assert(runtime_file_pread(fd, got, 11, -1) == -EINVAL);
    assert(runtime_file_pread(fd, NULL, 0, 0) == 0);
    if (n) assert(runtime_file_pread(fd, NULL, 1, 0) == -EFAULT);
    compare(original, entry, fd, 0, 113);
    compare(original, entry, fd, n, 16);
    compare(original, entry, fd, n + 31, 32);
    if (n > 12) compare(original, entry, fd, n - 12, 31);
    if (n > G3_BLOCK_SIZE) compare(original, entry, fd, G3_BLOCK_SIZE - 29, 109);
    if (!sample) {
        for (uint64_t i = 0; i < n; i += G3_BLOCK_SIZE)
            compare(original, entry, fd, i, G3_BLOCK_SIZE);
        if (n > 2 * G3_BLOCK_SIZE) compare(original, entry, fd, G3_BLOCK_SIZE - 3, sizeof(got));
        for (int i = 0; i < 80; ++i)
            compare(original, entry, fd, (uint64_t)rand() % (n + 1), (size_t)rand() % 131072);
    }
    assert(runtime_file_close(fd) == 0);
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    int status = runtime_file_attach_romfs(argv[2]);
    if (!strcmp(argv[1], "reject")) return status < 0 ? 0 : 3;
    assert(status == 0 && runtime_file_attach_romfs(argv[2]) == -EBUSY);
    assert(!runtime_file_mount("/app0", argv[2]) && !runtime_file_mount("/hostapp", argv[2]));
    if (argc < 5) return 2;
    if (!strcmp(argv[1], "corrupt")) {
        int fd = (int)runtime_file_open(argv[3], 0, 0);
        int64_t off = strtoll(argv[4], NULL, 10);
        assert(fd >= 3 && runtime_file_lseek(fd, off, SEEK_SET) == off);
        assert(runtime_file_read(fd, got, 1) == -EIO);
        assert(runtime_file_lseek(fd, 0, SEEK_CUR) == off);
        assert(runtime_file_pread(fd, got, 1, off) == -EIO);
        assert(runtime_file_close(fd) == 0);
    } else {
        int sample = !strcmp(argv[1], "sample");
        romfs_img *original = romfs_image_open_file(argv[3]);
        assert(original);
        srand(20261223);
        for (int i = 4; i < argc; ++i) exercise(original, argv[i], sample);
        romfs_image_close(original);
        printf("%s guest files passed %u read/pread comparisons, %u cross-block ranges\n",
               romBlocks ? "Compact" : "Full", comparisons, crossings);
    }
    G3BlocksClose(romBlocks);
    romfs_image_close(rom);
    return 0;
}
