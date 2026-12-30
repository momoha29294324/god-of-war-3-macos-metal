// SPDX-License-Identifier: GPL-2.0-or-later
// Read-only counterpart of prebake_index.py. PS4Recomp ps4_gnm_shader_cache.mm
// stores GCN blobs per permutation. Here paired Metal libraries live in a
// pinned DMROMFS span, so only the index needs to stay resident.
#pragma once
#include <CommonCrypto/CommonDigest.h>
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <unistd.h>
#include <vector>
#include <zlib.h>

struct G3PrebakeIndex {
    // The field named vertex on disk originally stored a VS/PS flag.
    // SingleFragment retains the guest MSAA specialization but its Metal
    // function reads a single physical sample. Never offer it to a 2x draw.
    enum : uint32_t { Fragment = 0, Vertex = 1, Compute = 2, SingleFragment = 3 };
    using Hash = std::array<uint8_t, 32>;
    struct Header { char magic[8]; Hash requirements; uint32_t routes, objects; };
    struct Route { uint64_t id; uint32_t index, reserved; };
    struct Object {
        uint64_t owner, blobOffset, libraryOffset;
        uint32_t blobBytes, libraryBytes, codeBytes, vertex;
        Hash codeHash, blobHash, libraryHash;
        uint32_t stage() const { return vertex == SingleFragment ? Fragment : vertex; }
        bool acceptsDraw(bool vs, bool singleSample) const {
            return stage() == (vs ? Vertex : Fragment) && (vertex != SingleFragment || singleSample);
        }
    };
    static_assert(sizeof(Header)==48 && sizeof(Route)==16 && sizeof(Object)==136);
    std::vector<Route> routes;
    std::vector<Object> objects;
    int fd = -1;
    uint64_t start = 0, length = 0;
    G3PrebakeIndex() = default;
    G3PrebakeIndex(const G3PrebakeIndex &) = delete;
    ~G3PrebakeIndex() { if (fd >= 0) close(fd); }

    static Hash digest(const void *p, uint32_t size) {
        Hash h;
        CC_SHA256(p, size, h.data());
        return h;
    }
    bool read(uint64_t offset, void *p, size_t size) const {
        if (offset > length || size > length-offset) return false;
        return pread(fd, p, size, start+offset) == ssize_t(size);
    }
    bool load(int file, uint64_t offset, uint64_t size,const uint8_t *expectedIndex=nullptr) {
        if (file < 0 || fd >= 0 || size > INT64_MAX || offset > INT64_MAX-size) return false;
        fd = dup(file);
        start = offset;
        length = size;
        Header h{};
        if (fd < 0 || !read(0, &h, sizeof(h)) || std::memcmp(h.magic, "G3PREB01", 8) ||
            !h.objects || h.objects > h.routes || h.routes > (1u<<20)) return false;
        uint64_t at = sizeof(h) + h.routes*sizeof(Route), end = at + h.objects*sizeof(Object);
        if (end > size || (expectedIndex && end>(32u<<20))) return false;
        routes.resize(h.routes);
        objects.resize(h.objects);
        if (!read(sizeof(h), routes.data(), at-sizeof(h)) || !read(at, objects.data(), end-at)) return false;
        if (expectedIndex) {
            // Hash precisely the bytes retained for routing, not a second
            // read from the file. Lazy payload hashes are trusted only after this.
            CC_SHA256_CTX ctx;
            CC_SHA256_Init(&ctx);
            CC_SHA256_Update(&ctx,&h,sizeof(h));
            CC_SHA256_Update(&ctx,routes.data(),CC_LONG(routes.size()*sizeof(Route)));
            CC_SHA256_Update(&ctx,objects.data(),CC_LONG(objects.size()*sizeof(Object)));
            Hash actual;
            CC_SHA256_Final(actual.data(),&ctx);
            if (std::memcmp(actual.data(),expectedIndex,actual.size())) return false;
        }
        Route last{};
        for (const auto &r : routes) {
            if (!r.id || r.reserved || r.index >= h.objects || r.id < last.id ||
                (r.id == last.id && r.index <= last.index)) return false;
            last = r;
        }
        auto valid = [&](uint64_t pos, uint32_t n) {
            return n && n <= (16u<<20) && pos >= end && pos <= size && n <= size-pos;
        };
        for (const auto &o : objects) {
            if (!o.owner || o.vertex > SingleFragment || o.codeBytes < 8 || o.codeBytes > 65536 || o.codeBytes%4 ||
                !valid(o.blobOffset,o.blobBytes) || !valid(o.libraryOffset,o.libraryBytes)) return false;
        }
        return true;
    }
    static bool unpack(std::vector<uint8_t> &data) {
        if (data.size() >= 8 && !std::memcmp(data.data(), "G3Z1", 4)) {
            uint32_t size = 0;
            std::memcpy(&size,data.data()+4,4);
            if (!size || size > (16u<<20)) return false;
            std::vector<uint8_t> raw(size);
            uLongf written=size;
            uLong used=data.size()-8;
            if (uncompress2(raw.data(), &written, data.data()+8, &used) != Z_OK ||
                written != size || used != data.size()-8) return false;
            data.swap(raw);
        }
        return data.size() >= 4 && !std::memcmp(data.data(), "GCNS", 4);
    }
    bool payload(uint64_t offset, uint32_t n, const Hash &hash, std::vector<uint8_t> &out) const {
        out.resize(n);
        return read(offset, out.data(), n) && digest(out.data(), n) == hash;
    }
};
