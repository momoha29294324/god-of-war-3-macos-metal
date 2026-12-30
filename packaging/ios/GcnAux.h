// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "GuestAux.h"
#include <gcn_recompiler.h>
#include <stdexcept>
#include <string>

// Check both adapters against the compiler's public C wire type.
static_assert(sizeof(G3GcnAux)==sizeof(gcn_push_data));
static_assert(offsetof(gcn_push_data,xoffset)==offsetof(G3GcnAux,viewport[0]));
static_assert(offsetof(gcn_push_data,yoffset)==offsetof(G3GcnAux,viewport[1]));
static_assert(offsetof(gcn_push_data,xscale)==offsetof(G3GcnAux,viewport[2]));
static_assert(offsetof(gcn_push_data,yscale)==offsetof(G3GcnAux,viewport[3]));
static_assert(offsetof(gcn_push_data,buf_offsets)==offsetof(G3GcnAux,buf_offsets));
static_assert(offsetof(gcn_push_data,buf_sizes)==offsetof(G3GcnAux,buf_sizes));
static_assert(sizeof(gcn_push_data::buf_sizes)==sizeof(G3GcnAux::buf_sizes));

// Validate the input to SPIRV-Cross once per new translation. The final
// Metal pipeline checks the actual post-conversion types and alignment.
template <typename Compiler>
static void g3CheckGcnPush(const Compiler &cross) {
    const auto blocks=cross.get_shader_resources().push_constant_buffers;
    if (blocks.empty()) return;
    if (blocks.size()!=1) throw std::runtime_error("ambiguous GCN push constants");
    const auto &block=cross.get_type(blocks[0].base_type_id);
#define GCN_FIELD(index, name, type, offset, count, cpu) {#name, offset, count},
    static constexpr struct { const char *name; unsigned offset, count; }
        fields[]={G3_AUX_GCN_FIELDS(GCN_FIELD)};
#undef GCN_FIELD
    if (block.member_types.size()!=sizeof(fields)/sizeof(fields[0]))
        throw std::runtime_error("GCN push constant field count mismatch");
    for (unsigned i=0;i<block.member_types.size();++i) {
        const auto &field=fields[i];
        const auto &array=cross.get_type(block.member_types[i]).array;
        if (cross.type_struct_member_offset(block,i)!=field.offset ||
            (field.count ? (array.size()!=1 || array[0]!=field.count ||
                            cross.type_struct_member_array_stride(block,i)!=sizeof(uint32_t)) : !array.empty()))
            throw std::runtime_error(std::string("GCN push layout mismatch at ")+field.name);
    }
}
