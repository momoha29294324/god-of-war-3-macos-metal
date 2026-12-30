    if (!dst_gds && n == 8 && ((uintptr_t)d & 7u) == 0) {
        uint64_t val = 0;
        memcpy(&val, sp, 8);
        __atomic_store_n((uint64_t *)d, val, __ATOMIC_RELEASE);
    } else if (!dst_gds && n == 4 && ((uintptr_t)d & 3u) == 0) {
        uint32_t val = 0;
        memcpy(&val, sp, 4);
        __atomic_store_n((uint32_t *)d, val, __ATOMIC_RELEASE);
    } else {
        memmove(d, sp, n);
    }
