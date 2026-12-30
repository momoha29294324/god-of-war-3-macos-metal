// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only bridge. Share the Play binding map, viewport conversion and MSL
// options verbatim. Never install a GCN blob that cannot be restored.
#include "LiveShader.cpp"

extern "C" const char *g3PrebakeSource(const void *blob, size_t length, bool vertex,
                                        uint64_t owner, size_t codeSize, char *why, size_t capacity) try {
    Translation t{};
    t.vertex = vertex;
    gcn_shader *raw = nullptr;
    char message[512]{};
    check(gcn_shader_deserialize(blob, length, 0, &raw, message, sizeof(message)) == GCN_OK && raw,
          message[0] ? message : "cannot restore GCN candidate");
    t.shader.reset(raw);
    gcn_shader_get_info(raw, &t.info);
    check(t.info.pgm_hash == owner && t.info.code_size == codeSize &&
          t.info.hw_stage == (vertex ? GCN_HW_VS : GCN_HW_PS) &&
          t.info.sw_stage == (vertex ? GCN_SW_VERTEX : GCN_SW_FRAGMENT),
          "wrong GCN program, length or stage");
    checkSupported(t.info);
    static thread_local std::string source;
    source = metal(t);
    return source.c_str();
} catch (const std::exception &e) {
    std::snprintf(why, capacity, "%s", e.what());
    return nullptr;
} catch (...) {
    std::snprintf(why, capacity, "cannot restore Metal specialization");
    return nullptr;
}
