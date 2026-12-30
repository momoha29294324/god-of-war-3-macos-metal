// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include "GuestAux.h"

enum { G3AuxInvalid = -1 };

// Call after alias, clip, specialization and library selection. Static layouts
// were verified against the AIR of the two exact libraries pinned at mount.
static inline int g3AuxLayout(NSDictionary *catalog, BOOL supplement, NSString *stage, NSString *name) {
    NSString *bank=supplement ? @"supplement" : @"guest";
    NSDictionary *entries=catalog[bank][stage];
    NSNumber *value=[entries isKindOfClass:NSDictionary.class] && name ? entries[name] : nil;
    if ([value isKindOfClass:NSNumber.class] && ([value isEqual:@(G3_AUX_NONE)] ||
        [value isEqual:@(G3_AUX_SCENE)] || [value isEqual:@(G3_AUX_GCN)])) return value.intValue;
    NSLog(@"Missing or unknown AUX layout %@/%@/%@ (%@)",bank,stage,name,value);
    return G3AuxInvalid;
}

static inline BOOL g3SceneCompatible(int layout) {
    return layout==G3_AUX_NONE || layout==G3_AUX_SCENE;
}

// GCN specializations can come from a seekable bank, the device cache or
// first-use translation. Only inspect the selected pipeline once. A function
// with no push argument must not be mistaken for missing type reflection.
static inline int g3LiveAuxLayout(NSArray<id<MTLBinding>> *bindings, NSString *stage, NSString *name) {
    if (!bindings) return G3AuxInvalid;
    for (id<MTLBinding> binding in bindings) {
        if (binding.type!=MTLBindingTypeBuffer || binding.index!=0) continue;
        id<MTLBufferBinding> buffer=(id)binding;
        NSArray<MTLStructMember *> *members=buffer.bufferStructType.members;
        if (buffer.access!=MTLBindingAccessReadOnly || buffer.bufferDataSize!=G3_AUX_GCN_SIZE ||
            buffer.bufferAlignment!=G3_AUX_ALIGNMENT || !members.count) {
            NSLog(@"Invalid AUX %@/%@ size=%lu alignment=%lu members=%lu",stage,name,
                  (unsigned long)buffer.bufferDataSize,(unsigned long)buffer.bufferAlignment,(unsigned long)members.count);
            return G3AuxInvalid;
        }
#define AUX_TYPE_float MTLDataTypeFloat
#define AUX_TYPE_uint MTLDataTypeUInt
#define AUX_TYPE_uint4 MTLDataTypeUInt4
#define AUX_TYPE_uint2 MTLDataTypeUInt2
#define AUX_MEMBER(index, field, type, off, length, cpu) { @#field, AUX_TYPE_##type, off, length },
        static const struct { __unsafe_unretained NSString *field; MTLDataType type; NSUInteger offset, length; }
            expected[]={G3_AUX_GCN_FIELDS(AUX_MEMBER)};
#undef AUX_MEMBER
#undef AUX_TYPE_float
#undef AUX_TYPE_uint
#undef AUX_TYPE_uint2
#undef AUX_TYPE_uint4
        if (members.count!=sizeof(expected)/sizeof(expected[0])) {
            NSLog(@"Invalid AUX %@/%@ member count %lu",stage,name,(unsigned long)members.count);
            return G3AuxInvalid;
        }
        for (NSUInteger i=0;i<members.count;i++) {
            MTLStructMember *m=members[i];
            MTLArrayType *a=m.dataType==MTLDataTypeArray ? m.arrayType : nil;
            if (![m.name isEqual:expected[i].field] || m.offset!=expected[i].offset ||
                (a ? a.elementType : m.dataType)!=expected[i].type ||
                a.arrayLength!=expected[i].length || (a && a.stride!=sizeof(uint32_t))) {
                NSLog(@"Invalid AUX %@/%@ member %@ at %lu, got %@ at %lu",stage,name,expected[i].field,
                      (unsigned long)expected[i].offset,m.name,(unsigned long)m.offset);
                return G3AuxInvalid;
            }
        }
        return G3_AUX_GCN;
    }
    return G3_AUX_NONE;
}
