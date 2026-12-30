        uint32_t v = p[1];
        if (!dst_gds && n == 8 && ((uintptr_t)d & 7u) == 0) {
            const uint64_t val = (uint64_t)v | ((uint64_t)v << 32);
            __atomic_store_n((uint64_t *)d, val, __ATOMIC_RELEASE);
        } else if (!dst_gds && n == 4 && ((uintptr_t)d & 3u) == 0) {
            __atomic_store_n((uint32_t *)d, v, __ATOMIC_RELEASE);
        } else {
            for (uint32_t i = 0; i + 4 <= n; i += 4) memcpy(d + i, &v, 4);
        }
