// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include "LiveShader.h"
#if G3_PLAY_ASPECT
#import "SingleSampleMSL.h"
#include "PlayQuality.h"
#endif

// Keep the Metal object for the lifetime of its GCN entry. An independent
// NSCache can discard it between two consecutive draws under memory pressure.
typedef struct {
    __strong id<MTLLibrary> library;
    __strong id<MTLComputePipelineState> computePipeline;
    __strong NSData *psoRecord;
    __strong NSString *psoEntry;
    uint32_t token;
    uint16_t directFragmentImages;
    BOOL psoRecordAccepted,psoRestored,computeHasPush,prebaked;
} G3LiveLibrarySlot;

// No executable CPU pages, generated guest code or platform shader fallback.
// The only compiler here accepts MSL 4.0 and is owned by the Metal 4 device.
static inline id<MTLLibrary> g3LiveLibrary(id<MTL4Compiler> compiler, G3LiveLibrarySlot *libraries,
                                          G3LiveResult result, NSError **error) {
    if (!result.token || result.slot>=G3LiveCacheLimit) return nil;
    G3LiveLibrarySlot *slot=libraries+result.slot;
    if (slot->token==result.token) return slot->library;
    slot->prebaked=NO;
    slot->computePipeline=nil;
    slot->psoRecord=nil;
    slot->psoEntry=nil;
    slot->psoRecordAccepted=slot->psoRestored=NO;
    id<MTLLibrary> library=nil;
    if (result.librarySize) {
        dispatch_data_t data=dispatch_data_create(result.library,result.librarySize,nil,DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        NSError *rejection=nil;
        library=[compiler.device newLibraryWithData:data error:&rejection];
        if ([library.functionNames containsObject:@"g3_live"]) {
            NSLog(@"Metal 4 precompiled %016llx token=%u",(unsigned long long)result.program,result.token);
            slot->prebaked=YES;
            slot->library=library;
            slot->token=result.token;
            return library;
        }
        if (!result.entry && !result.source) {
            if (error) *error=rejection;
            return nil;
        }
        NSLog(@"Metal 4 precompiled fallback %016llx token=%u reason=%@",
              (unsigned long long)result.program,result.token,
              rejection.localizedDescription ?: @"missing g3_live export");
        result.source=g3LiveFallbackSource(result);
    }
    if (!result.source) return nil;
    MTL4LibraryDescriptor *desc=[MTL4LibraryDescriptor new];
    desc.source=[NSString stringWithUTF8String:result.source];
#if G3_PLAY_ASPECT
    if (g3ActiveQuality.singleSample) {
        NSString *specialized=g3SingleSampleMSL(desc.source);
        if (!specialized) return nil;
        desc.source=specialized;
    }
#endif
    MTLCompileOptions *options=[MTLCompileOptions new];
    options.languageVersion=MTLLanguageVersion4_0;
    options.mathMode=MTLMathModeSafe;
    options.mathFloatingPointFunctions=MTLMathFloatingPointFunctionsPrecise;
    desc.options=options;
    library=[compiler newLibraryWithDescriptor:desc error:error];
    if (![library.functionNames containsObject:@"g3_live"]) return nil;
    slot->library=library;
    slot->token=result.token;
    return library;
}
