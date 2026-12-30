// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include "DrawPsoKey.h"
#include "PsoResident.h"
#import "PsoExactKey.h"

typedef NSMutableDictionary<NSNumber *, NSMutableSet<G3PsoExactKey *> *> G3DrawPsoLiveIndex;

static inline void g3DrawPsoIndexKey(G3DrawPsoLiveIndex *index,const G3PipelineKey *key) {
    if (!(key->liveVS || key->livePS)) return;
    G3PsoExactKey *row=[[G3PsoExactKey alloc] initWithData:[NSData dataWithBytes:key length:sizeof(*key)]];
    uint32_t tokens[2]={key->liveVS,key->livePS==key->liveVS ? 0 : key->livePS};
    for (unsigned i=0;i<2;i++) if (tokens[i]) {
        NSNumber *token=@(tokens[i]);
        NSMutableSet<G3PsoExactKey *> *rows=index[token];
        if (!rows) index[token]=rows=[NSMutableSet set];
        [rows addObject:row];
    }
}

static inline void g3DrawPsoUnindex(void *context,const void *bytes) {
    G3DrawPsoLiveIndex *index=(__bridge G3DrawPsoLiveIndex *)context;
    G3PipelineKey key; memcpy(&key,bytes,sizeof key);
    if (!(key.liveVS || key.livePS)) return;
    G3PsoExactKey *row=[[G3PsoExactKey alloc] initWithData:[NSData dataWithBytes:&key length:sizeof key]];
    uint32_t tokens[2]={key.liveVS,key.livePS==key.liveVS ? 0 : key.livePS};
    for (unsigned i=0;i<2;i++) if (tokens[i]) {
        NSNumber *token=@(tokens[i]);
        NSMutableSet<G3PsoExactKey *> *rows=index[token];
        [rows removeObject:row];
        if (!rows.count) [index removeObjectForKey:token];
    }
}

static inline void g3DrawPsoRetireToken(G3DrawPsoLiveIndex *index,G3PsoResident *cache,
                                      uint32_t token,void (*release)(void *)) {
    if (!token) return;
    for (G3PsoExactKey *row in [index[@(token)] allObjects]) {
        g3PsoResidentDelete(cache,row.data.bytes,release,g3DrawPsoUnindex,(__bridge void *)index);
    }
}
