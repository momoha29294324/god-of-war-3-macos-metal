// SPDX-License-Identifier: GPL-2.0-or-later
// Host tool only. Use the paired recompiler's deserializer, never guess
// offsets inside a serialized StageSpecialization.
#include "PrebakeIndex.h"
#include <api/gcn_shader_internal.h>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <memory>

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    int fd = open(argv[1], O_RDONLY);
    G3PrebakeIndex index;
    if (!index.load(fd, std::strtoull(argv[2], nullptr, 10),
                    std::strtoull(argv[3], nullptr, 10))) return 3;
    close(fd);
    for (size_t i = 0; i < index.objects.size(); ++i) {
        const auto &o = index.objects[i];
        if (o.vertex != G3PrebakeIndex::Vertex) continue;
        std::vector<uint8_t> blob;
        if (!index.payload(o.blobOffset, o.blobBytes, o.blobHash, blob) ||
            !G3PrebakeIndex::unpack(blob)) return 4;
        char error[512]{};
        gcn_shader *raw = nullptr;
        if (gcn_shader_deserialize(blob.data(), blob.size(), 0, &raw, error, sizeof(error)) != GCN_OK || !raw) {
            std::fprintf(stderr, "object %zu: %s\n", i, error);
            return 5;
        }
        std::unique_ptr<gcn_shader, decltype(&gcn_shader_destroy)> shader(raw, gcn_shader_destroy);
        gcn_shader_info info{};
        gcn_shader_get_info(raw, &info);
        const auto &inputs = raw->spec.vs_attribs;
        if (info.pgm_hash != o.owner || info.code_size != o.codeBytes ||
            info.hw_stage != GCN_HW_VS || info.sw_stage != GCN_SW_VERTEX ||
            info.translation_failed || info.fetch_shader_inlined ||
            info.num_vertex_attribs != inputs.size() || inputs.size() > 12) return 6;
        std::printf("%zu\t", i);
        for (unsigned j = 0; j < inputs.size(); ++j) {
            gcn_vertex_attrib a{};
            const auto &v = inputs[j];
            if (!gcn_shader_get_vertex_attrib(raw, j, &a) || a.location != j ||
                a.step_rate || a.inst_offset || a.divisor || v.divisor || !v.fetchable) return 7;
            std::printf("%02x", unsigned(v.num_class));
            for (auto c : v.dst_select.array) std::printf("%02x", unsigned(c));
        }
        std::puts("");
    }
    return std::ferror(stdout) ? 8 : 0;
}
