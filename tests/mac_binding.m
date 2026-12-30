// SPDX-License-Identifier: GPL-2.0-or-later
// Real Metal 4 pipeline reflection; fake guest memory and binding destinations.
// BindingStage.inc and BindingMethod.inc are extracted from
// Geometry.inc by test_mac_binding.py so the production methods are tested.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "MetalReplay.h"
#include "PostCoverage.h"
#import "SceneTexture.h"
#import "TextureCapture.h"
#include "UniformSnapshot.h"
#include "PrePlayGraphics.h"
#include "LiveShader.h"
#include <string.h>
#include "PerfPhases.h"
#include "TextureReduction.h"
#include "BindingStage.inc"
#include "VertexInput.h"
#include "QuadInput.h"
#include "MeshInput.h"
#include "GradeFetch.h"
#include "DrawPsoKey.h"
#include "PsoResident.h"

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); return 1; } } while (0)

static struct { unsigned line, kind, index; int expected, actual; } g3IndexedDiagnostic;
static void g3RenderLog(const char *format,...) { (void)format; }
static uint64_t generation=2;
uint64_t runtime_memory_metal_generation(void) { return generation; }
static uint8_t guestA[32], guestB[32], guestC[32];
static uint8_t guestWide[65536];
static uint64_t bound[2][32];
static unsigned addressWrites[32];
static unsigned imageCalls, samplerCalls, imageSlots, samplerSlots;
static __unsafe_unretained id<MTL4ArgumentTable> g_vt;
void g3TextureProbeBytes(G3TextureDrawProbe *probe,const void *data,size_t size) {
    (void)probe; (void)data; (void)size; abort(); // regular binding must not execute the diagnostic
}

static BOOL g3Read(uintptr_t address,void *out,size_t length) {
    if (address==0x80000 && length<=sizeof(guestWide)) {
        memcpy(out,guestWide,length);
        return YES;
    }
    const uintptr_t bases[]={0x1000,0x2000,0x3000};
    const uint8_t *data[]={guestA,guestB,guestC};
    for (unsigned i=0;i<3;i++) {
        if (address>=bases[i] && length<=sizeof(guestA) && address-bases[i]<=sizeof(guestA)-length) {
            memcpy(out,data[i]+address-bases[i],length);
            return YES;
        }
    }
    return NO;
}
int runtime_memory_metal_matches(uintptr_t address,const void *expected,uint64_t size) {
    if (address==0x80000) return size<=sizeof(guestWide) && !memcmp(expected,guestWide,size);
    uint8_t bytes[32];
    return size<=sizeof(bytes) && g3Read(address,bytes,size) && !memcmp(expected,bytes,size);
}
static void enc_r_args(id<MTL4RenderCommandEncoder> encoder,MTLRenderStages stage,
                       MTLGPUAddress address,NSUInteger index) {
    (void)encoder;
    if (index<32) ++addressWrites[index];
    if (index<32) bound[stage==MTLRenderStageVertex ? 0 : 1][index]=address;
}
static BOOL reuseBinding;
static BOOL g3TableImage(id<MTL4ArgumentTable> table,NSUInteger index,MTLResourceID resource,BOOL sampler,id owner) {
    (void)owner;
    (void)table; (void)index; (void)resource;
    if (reuseBinding) return NO;
    if (sampler) { samplerCalls++; samplerSlots|=1u<<index; }
    else { imageCalls++; imageSlots|=1u<<index; }
    return YES;
}
static id<MTLTexture> g3BGR(id<MTLTexture> texture,MTLPixelFormat format) {
    (void)format;
    return texture;
}

#include "GeometryPass.inc"

@interface ResidencySpy : NSObject
@property(nonatomic,strong) NSMutableArray *allocations;
- (void)addAllocation:(id)allocation;
@end
@implementation ResidencySpy
- (instancetype)init {
    if ((self=[super init])) _allocations=[NSMutableArray array];
    return self;
}
- (void)addAllocation:(id)allocation { [_allocations addObject:allocation]; }
@end

#import "MaterialGroup.h"

// These tests exercise regular bindings with optional capture off.
// A diagnostic lookup or report on this path is a test failure.
_Atomic bool g3TraceActive=false;
unsigned gow3_ios_slot(uintptr_t address) { (void)address; abort(); }
#define G3_SURFACE_GET(address) ((id<MTLTexture>)nil)
void g3TraceBindingFailure(const uint32_t *t,BOOL fragment,NSUInteger slot,NSInteger expected,NSInteger actual,
                           id<MTLTexture> surface,BOOL rejectedOwner) {
    (void)t; (void)fragment; (void)slot; (void)expected; (void)actual;
    (void)surface; (void)rejectedOwner;
    abort();
}
@interface BindingScreen : NSObject {
    G3TextureCapture *_textureCapture;
    BOOL _traceRejectedColor;
    id<MTLTexture> _targets[16];
    G3MaterialGroups *_materialGroups;
    G3Pass *_pass;
    G3Range _cached[2];
    G3Uniforms _uniform;
    BOOL _useUniformSnapshots;
}
@property(nonatomic,strong) NSMutableArray *snapshots;
@property(nonatomic,strong) id<MTLTexture> image, feedbackCopy, guestColor;
@property(nonatomic,strong) id<MTLSamplerState> sampler;
@property(nonatomic) unsigned copies;
- (id<MTLTexture>)material:(const uint32_t *)descriptor multisample:(BOOL)multisample reduce:(BOOL)reduce;
- (id<MTLSamplerState>)materialSampler:(const uint32_t *)descriptor;
- (id<MTLTexture>)readableCopy:(id<MTLTexture>)texture;
- (BOOL)bindStage:(G3Stage *)stage plan:(NSArray *)plan table:(id<MTL4ArgumentTable>)table
          objects:(NSMutableArray *)objects set:(id<MTLResidencySet>)set output:(id<MTLTexture>)base;
- (void)newPass;
@end
static void dropDrawEntry(void *entry) { CFRelease(entry); }
@implementation BindingScreen
- (id<MTLTexture>)groupMaterial:(NSData *)key descriptor:(const uint32_t *)t {
    (void)key; (void)t; return _image;
}
- (instancetype)init {
    if ((self=[super init])) { _snapshots=[NSMutableArray array]; _useUniformSnapshots=YES; }
    return self;
}
- (G3Range)allocate:(NSUInteger)length {
    // Poison both the payload and the alignment padding so the production
    // upload path must initialize every byte the shader can inspect.
    NSUInteger aligned=(length+255)&~255ul;
    NSMutableData *v=[NSMutableData dataWithLength:aligned];
    memset(v.mutableBytes,0xa5,aligned);
    [_snapshots addObject:v];
    return (G3Range){(uintptr_t)v.mutableBytes,v.mutableBytes,aligned};
}
- (id<MTLTexture>)material:(const uint32_t *)descriptor multisample:(BOOL)multisample reduce:(BOOL)reduce { (void)descriptor; (void)multisample; (void)reduce; return _image; }
- (id<MTLSamplerState>)materialSampler:(const uint32_t *)descriptor { (void)descriptor; return _sampler; }
- (id<MTLTexture>)readableCopy:(id<MTLTexture>)texture { (void)texture; _copies++; return _feedbackCopy; }
- (id<MTLTexture>)indexedGuestColor:(const uint32_t *)t draw:(const G3Draw *)draw target:(id<MTLTexture>)target {
    (void)t; (void)draw; (void)target; return _guestColor;
}
#define _replay self
#include "BindingMethod.inc"
#undef _replay
- (void)newPass { g3UniformBegin(&_uniform,_uniform.epoch+1); memset(_cached,0,sizeof(_cached)); }
- (BOOL)bindStage:(G3Stage *)stage cachedPlan:(const G3CachedStage *)plan table:(id<MTL4ArgumentTable>)table
          objects:(NSMutableArray *)objects set:(id<MTLResidencySet>)set output:(id<MTLTexture>)base {
    return [self bindStage:stage plan:plan disableFocus:NO reduceTextures:NO table:table objects:objects set:set output:base cached:&_cached[table!=g_vt] grade:&(G3Grade){G3GradeOff} probe:NULL draw:&(G3Draw){0}];
}
- (BOOL)bindStage:(G3Stage *)stage plan:(NSArray *)plan table:(id<MTL4ArgumentTable>)table
          objects:(NSMutableArray *)objects set:(id<MTLResidencySet>)set output:(id<MTLTexture>)base {
    G3CachedStage cached=g3CacheStage(plan);
    return [self bindStage:stage cachedPlan:&cached table:table objects:objects set:set output:base];
}
@end

// Reflection metadata can also be constructed without a GPU, including
// inactive and writable bindings that a particular Metal compiler may omit.
@interface FakeBinding : NSObject
@property(nonatomic,copy) NSString *name;
@property(nonatomic) NSUInteger index, bufferDataSize;
@property(nonatomic) MTLBindingType type;
@property(nonatomic) MTLBindingAccess access;
@property(nonatomic) MTLTextureType textureType;
@property(nonatomic,getter=isUsed) BOOL used;
@end
@implementation FakeBinding
@end
@interface ReflectionSpy : NSObject
@property(nonatomic,strong) NSArray *vertexBindings, *fragmentBindings;
@end
@implementation ReflectionSpy
@end
@interface PipelineSpy : NSObject
@property(nonatomic,strong) ReflectionSpy *reflection;
@end
@implementation PipelineSpy
@end

static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> lib,NSString *name) {
    MTL4LibraryFunctionDescriptor *d=[MTL4LibraryFunctionDescriptor new];
    d.library=lib; d.name=name;
    return d;
}
static const G3BindingOp *findOp(NSArray *plan,NSString *name) {
    NSUInteger i=[plan[1] indexOfObject:name];
    if (i==NSNotFound) return NULL;
    NSData *data=plan[0];
    return ((const G3StagePlan *)data.bytes)->ops+i;
}
static id<MTLTexture> texture2D(id<MTLDevice> device) {
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                              width:4 height:4 mipmapped:NO];
    d.usage=MTLTextureUsageShaderRead;
    return [device newTextureWithDescriptor:d];
}
static void descriptor(uint32_t *d,uint32_t address) {
    d[0]=address; d[1]=4u<<16; d[2]=4; d[3]=0;
}

int main(int argc,const char *argv[]) {
    @autoreleasepool {
        if (argc!=2) return 2;
        CHECK(g3MeshField(4096,40,16,4124,40,16,MTLVertexFormatUChar4Normalized)==29);
        CHECK(g3MeshField(4096,32,16,4120,32,16,MTLVertexFormatShort4)==25);
        CHECK(g3MeshField(4096,28,16,4116,28,16,MTLVertexFormatShort4Normalized)==21);
        CHECK(g3MeshField(4096,20,16,4108,20,16,MTLVertexFormatShort4Normalized)==13);
        CHECK(g3MeshField(4096,28,16,4096,28,16,MTLVertexFormatFloat4)==1);
        CHECK(!g3MeshField(4096,20,16,4116,20,16,MTLVertexFormatShort4Normalized));
        CHECK(!g3MeshField(4096,40,16,4124,40,15,MTLVertexFormatUChar4Normalized));
        CHECK(!g3MeshField(4096,40,16,4124,32,16,MTLVertexFormatUChar4Normalized));
        CHECK(!g3MeshField(4096,40,16,4124,40,16,MTLVertexFormatFloat4));
        CHECK(!g3MeshField(4096,40,16,4092,40,16,MTLVertexFormatFloat4));
        CHECK(!g3MeshField(0,28,16,0,28,16,MTLVertexFormatFloat4));
        CHECK(!g3MeshField(4098,28,16,4098,28,16,MTLVertexFormatFloat4));
        G3Stage quad={.attributeCount=7};
        const unsigned fields[]={0,8,20,28,36,0,0}, formats[]={11,13,11,11,13,14,14};
        for (unsigned i=0;i<7;++i) {
            uint32_t *a=quad.attributes[i];
            a[0]=0x1000+fields[i]; a[1]=48<<16; a[2]=6; a[3]=(formats[i]<<15)|(7<<12);
        }
        CHECK(g3InterleavedQuad(&quad));
        for (unsigned i=0;i<7;++i) {
            G3Stage altered=quad;
            altered.attributes[i][0]+=4;
            CHECK(!g3InterleavedQuad(&altered));
            altered=quad; altered.attributes[i][1]=52<<16;
            CHECK(!g3InterleavedQuad(&altered));
            altered=quad; altered.attributes[i][2]=5;
            CHECK(!g3InterleavedQuad(&altered));
            altered=quad; altered.attributes[i][3]^=1<<12;
            CHECK(!g3InterleavedQuad(&altered));
        }
        quad.attributeCount=6;
        CHECK(!g3InterleavedQuad(&quad));
        uint8_t fetch[]={0,0,0,0,0,4,5,6,1};
        CHECK(g3InputMatches(fetch,(10u<<15)|0x3ac));
        CHECK(!g3InputMatches(fetch,(10u<<15)|0x000));
        CHECK(!g3InputMatches(fetch,(10u<<15)|(4u<<12)|0x3ac));
        CHECK(g3InputMatches(fetch,(7u<<15)|0x32e));
        fetch[0]=1;
        CHECK(!g3InputMatches(fetch,(10u<<15)|0x3ac));
        uint32_t reserved=(1u<<25)|(1u<<28);
        for (unsigned i=0;i<12;i++) {
            unsigned slot=g3VertexSlot(i);
            CHECK(slot>=16 && slot<30 && !(reserved&(1u<<slot)));
            reserved|=1u<<slot;
        }
        uint32_t ud[16]={[2]=32,[8]=99},last;
        G3DrawOffsets offsets=g3DrawOffsets(512,ud,2,8);
        CHECK(offsets.vertex==512 && offsets.instance==99);
        offsets=g3DrawOffsets(0,ud,2,-1);
        CHECK(offsets.vertex==32 && offsets.instance==0);
        uint16_t small[3]={2,8,4};
        uint32_t wide[3]={7,65536,6};
        CHECK(g3LastVertex(NULL,0,3,584,&last) && last==586);
        CHECK(g3LastVertex(small,2,3,512,&last) && last==520);
        CHECK(g3LastVertex(wide,4,3,(uint32_t)-6,&last) && last==65530);
        CHECK(!g3LastVertex(wide,4,3,(uint32_t)-7,&last));
        CHECK(!g3LastVertex(NULL,0,2,UINT32_MAX,&last));
        CHECK(!g3LastVertex(small,2,3,0xffff8,&last));
        if (@available(macOS 26.0,*)) {
            id<MTLDevice> device=MTLCreateSystemDefaultDevice();
            if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
                fprintf(stderr,"Metal 4 device unavailable\n"); return 77;
            }
            NSData *bytes=[NSData dataWithContentsOfFile:@(argv[1])];
            CHECK(bytes.length);
            dispatch_data_t libData=dispatch_data_create(bytes.bytes,bytes.length,nil,^{ (void)bytes; });
            NSError *error=nil;
            id<MTLLibrary> library=[device newLibraryWithData:libData error:&error];
            if (!library) fprintf(stderr,"Library: %s\n",error.localizedDescription.UTF8String);
            CHECK(library);
            id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
            CHECK(compiler);
            MTL4RenderPipelineDescriptor *d=[MTL4RenderPipelineDescriptor new];
            d.vertexFunctionDescriptor=function(library,@"binding_vertex");
            d.fragmentFunctionDescriptor=function(library,@"binding_fragment");
            d.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA8Unorm;
            d.rasterSampleCount=1;
            MTL4PipelineOptions *options=[MTL4PipelineOptions new];
            options.shaderReflection=MTL4ShaderReflectionBindingInfo | MTL4ShaderReflectionBufferTypeInfo;
            d.options=options;
            id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:d compilerTaskOptions:nil error:&error];
            if (!pipeline) fprintf(stderr,"Pipeline: %s\n",error.localizedDescription.UTF8String);
            CHECK(pipeline && pipeline.reflection);
            BindingScreen *screen=[BindingScreen new];
            BOOL failedFragment=NO;
            CHECK(!g3MakeDrawPipeline(pipeline,G3AuxInvalid,G3_AUX_SCENE,&failedFragment) && !failedFragment);
            CHECK(!g3MakeDrawPipeline(pipeline,G3_AUX_NONE,G3AuxInvalid,&failedFragment) && failedFragment);
            G3DrawPipeline *plans=g3MakeDrawPipeline(pipeline,G3_AUX_NONE,G3_AUX_SCENE,&failedFragment);
            CHECK(plans && plans->state==pipeline);
            NSArray *vertex=plans->vertexPlan.storage, *fragment=plans->fragmentPlan.storage;
            CHECK(vertex && fragment);
            CHECK(plans->vertexPlan.bindings==[vertex[0] bytes]);
            CHECK(plans->fragmentPlan.bindings==[fragment[0] bytes]);
            CHECK(plans->vertexPlan.bindings!=plans->fragmentPlan.bindings);
            const G3BindingOp *constant=findOp(vertex,@"constant_alias_3"), *ssbo=findOp(vertex,@"ssbo_5");
            const G3BindingOp *image=findOp(fragment,@"image"), *sampler=findOp(fragment,@"state");
            CHECK(constant && constant->used && constant->type==MTLBindingTypeBuffer &&
                  constant->nameKind==G3BindConstant && constant->number==3 &&
                  constant->index==4 && constant->bufferSize==16);
            CHECK(ssbo && ssbo->used && ssbo->type==MTLBindingTypeBuffer &&
                  ssbo->nameKind==G3BindSSBO && ssbo->number==5 && ssbo->index==5);
            CHECK(image && image->used && image->type==MTLBindingTypeTexture && image->index==0 &&
                  image->access==MTLBindingAccessReadOnly && image->textureType==MTLTextureType2D);
            CHECK(sampler && sampler->used && sampler->type==MTLBindingTypeSampler && sampler->index==0);
            CHECK(g3LiveAuxLayout(pipeline.reflection.vertexBindings,@"vertex",@"binding_vertex")==G3_AUX_NONE);
            CHECK(g3LiveAuxLayout(pipeline.reflection.fragmentBindings,@"fragment",@"binding_fragment")==G3AuxInvalid);
            CHECK(!g3BindingStagePlan(pipeline.reflection.fragmentBindings,G3AuxInvalid));
            NSDictionary *catalog=@{@"guest":@{@"fragment":@{@"chosen":@(G3_AUX_SCENE)}},
                                     @"supplement":@{@"fragment":@{@"chosen":@(G3_AUX_GCN)}}};
            CHECK(g3AuxLayout(catalog,NO,@"fragment",@"chosen")==G3_AUX_SCENE);
            CHECK(g3AuxLayout(catalog,YES,@"fragment",@"chosen")==G3_AUX_GCN);
            CHECK(g3AuxLayout(catalog,YES,@"vertex",@"chosen")==G3AuxInvalid);
            CHECK(g3AuxLayout(catalog,NO,@"fragment",@"alias")==G3AuxInvalid);
            puts("PASS: real Metal 4 reflection");

            NSObject *table=[NSObject new];
            g_vt=(id<MTL4ArgumentTable>)(id)table;
            ResidencySpy *residency=[ResidencySpy new];
            NSMutableArray *objects=[NSMutableArray array];
            id<MTLTexture> base=texture2D(device);
            CHECK(base);
            for (unsigned i=0;i<32;i++) { guestA[i]=(uint8_t)(i+1); guestB[i]=(uint8_t)(i+41); guestC[i]=(uint8_t)(i+81); }
            G3Stage stage={0};
            stage.base=3; stage.buffers=2; stage.bufferAt[0]=0; stage.bufferAt[1]=4;
            descriptor(stage.descriptors,0x1000); descriptor(stage.descriptors+4,0x2000);
            stage.descriptors[3]=0x20077fac;
            CHECK([screen bindStage:&stage cachedPlan:&plans->vertexPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(!addressWrites[1] && !addressWrites[2]);
            CHECK(bound[0][4] && bound[0][5]);
            CHECK(!memcmp((void *)bound[0][4],guestA,16) && !memcmp((void *)bound[0][5],guestB,16));
            stage.descriptors[0]=0x3000;
            memset(guestB,0xd3,16);
            memset(bound,0,sizeof(bound));
            [screen newPass];
            [screen.snapshots removeAllObjects];
            CHECK([screen bindStage:&stage cachedPlan:&plans->vertexPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][4] && bound[0][5]);
            CHECK(!memcmp((void *)bound[0][4],guestC,16) && !memcmp((void *)bound[0][5],guestB,16));
            CHECK(((uint32_t *)bound[0][25])[5]==16);
            uint64_t firstBlock=bound[0][0];
            CHECK(firstBlock && bound[0][25]==firstBlock+768);
            guestB[0]^=1;
            CHECK([screen bindStage:&stage cachedPlan:&plans->vertexPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][0]==firstBlock && !memcmp((void *)bound[0][5],guestB,16));
            CHECK([screen bindStage:&stage cachedPlan:&plans->vertexPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][0]==firstBlock);
            NSArray *gcnVertex=g3BindingStagePlan(pipeline.reflection.vertexBindings,G3_AUX_GCN);
            CHECK([screen bindStage:&stage plan:gcnVertex table:g_vt objects:objects set:(id)residency output:base]);
            uint64_t changedBlock=bound[0][0];
            CHECK(changedBlock!=firstBlock && ((uint32_t *)changedBlock)[14]==16);
            CHECK(((uint32_t *)firstBlock)[14]==0);
            [screen newPass];
            CHECK([screen bindStage:&stage plan:gcnVertex table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][0]!=changedBlock);
            puts("PASS: per-pass Metal argument block lifetime");
            [screen newPass];
            G3Range c1=[screen uniform:0x1000 bytes:8 need:16];
            G3Range c2=[screen uniform:0x1000 bytes:8 need:16];
            CHECK(c1.contents && c1.contents==c2.contents && ((uint64_t *)c1.contents)[1]==0);
            guestA[0]^=1;
            G3Range c3=[screen uniform:0x1000 bytes:8 need:16];
            CHECK(c3.contents!=c1.contents && !memcmp(c3.contents,guestA,8));
            CHECK(memcmp(c1.contents,guestA,8));
            G3Range c4=[screen uniform:0x1000 bytes:16 need:16];
            CHECK(c4.contents!=c3.contents && !memcmp(c4.contents,guestA,16));
            CHECK(g3UniformIndex(0x1000,16)!=g3UniformIndex(0x1010,16));
            G3Range c5=[screen uniform:0x1010 bytes:16 need:16];
            CHECK(c5.contents!=c4.contents && !memcmp(c5.contents,guestA+16,16));
            CHECK([screen uniform:0x1000 bytes:16 need:16].contents==c4.contents);
            [screen newPass];
            G3Range c6=[screen uniform:0x1010 bytes:16 need:16];
            CHECK(c6.contents!=c5.contents);
            CHECK(![screen uniform:0x1011 bytes:16 need:16].contents);
            // A wide read-only descriptor must match through its final byte.
            // A shorter alias of the same allocation needs a fresh zero tail.
            size_t wide=sizeof(guestWide);
            memset(guestWide,0x7a,wide);
            G3Range before=[screen uniform:0x80000 bytes:wide need:wide];
            CHECK(before.contents && [screen uniform:0x80000 bytes:wide need:wide].contents==before.contents);
            guestWide[wide-1]=0xeb;
            G3Range updated=[screen uniform:0x80000 bytes:wide need:wide];
            CHECK(updated.contents && updated.contents!=before.contents);
            CHECK(((uint8_t *)before.contents)[wide-1]==0x7a && !memcmp(guestWide,updated.contents,wide));
            G3Range padded=[screen uniform:0x80000 bytes:wide-1 need:wide];
            CHECK(padded.contents && padded.contents!=updated.contents && !((uint8_t *)padded.contents)[wide-1]);
            [screen newPass];
            CHECK([screen uniform:0x80000 bytes:wide-1 need:wide].contents!=padded.contents);
            puts("PASS: versioned uniform snapshots");
            puts("PASS: live guest data");

            // Inactive aliases must never reorder compiler slots. A plan
            // never observes later changes to the original reflection object.
            FakeBinding *inactive=[FakeBinding new];
            inactive.name=@"constant_alias_3"; inactive.index=4; inactive.type=MTLBindingTypeBuffer;
            inactive.access=MTLBindingAccessReadOnly; inactive.bufferDataSize=16; inactive.used=NO;
            NSArray *frozen=g3BindingStagePlan(@[(id<MTLBinding>)(id)inactive],G3_AUX_NONE);
            inactive.name=@"changed"; inactive.index=12; inactive.used=YES;
            const G3BindingOp *saved=findOp(frozen,@"constant_alias_3");
            CHECK(saved && !saved->used && saved->index==4 && saved->bufferSize==16);
            // A DoF composite and another draw can read exactly the same guest constants.
            // The composite must edit a private copy even inside one encoder.
            float focus[20]={1,2,3,4,-1,-2,-3,5,1,6};
            memcpy(guestWide,focus,sizeof(focus));
            G3Stage composite={0};
            composite.base=3; composite.buffers=1;
            descriptor(composite.descriptors,0x80000);
            composite.descriptors[2]=20;
            id<MTL4ArgumentTable> focusTable=(id)[NSObject new];
            [screen newPass];
            CHECK([screen bindStage:&composite plan:frozen table:focusTable objects:objects set:(id)residency output:base]);
            const float *original=(const float *)bound[1][1];
            CHECK(original && !memcmp(original,focus,sizeof(focus)));
            G3Range auxBlock={0};
            G3CachedStage frozenStage=g3CacheStage(frozen);
            CHECK([screen bindStage:&composite plan:&frozenStage disableFocus:YES reduceTextures:NO table:focusTable objects:objects
                               set:(id)residency output:base cached:&auxBlock grade:&(G3Grade){G3GradeOff} probe:NULL draw:&(G3Draw){0}]);
            const float *neutral=(const float *)bound[1][1];
            CHECK(neutral && neutral!=original && neutral[0]==0 && neutral[4]==0 && neutral[8]==1);
            CHECK(!memcmp(original,focus,sizeof(focus)) && !memcmp(guestWide,focus,sizeof(focus)));
            CHECK([screen bindStage:&composite plan:frozen table:focusTable objects:objects set:(id)residency output:base]);
            CHECK((const float *)bound[1][1]==original);
            [screen newPass];
            G3Stage reordered=stage;
            reordered.descriptors[3]=0; reordered.descriptors[7]=0x20077fac;
            CHECK([screen bindStage:&reordered plan:frozen table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(reordered.bufferAt[0]==0 && reordered.bufferAt[1]==4);
            CHECK(!memcmp((void *)bound[0][1],guestC,16) && !memcmp((void *)bound[0][2],guestB,16));
            FakeBinding *secondAlias=[FakeBinding new];
            secondAlias.name=@"constant_alias_4"; secondAlias.index=5; secondAlias.type=MTLBindingTypeBuffer;
            secondAlias.bufferDataSize=48; secondAlias.used=NO;
            inactive.name=@"constant_alias_3"; inactive.used=NO;
            NSArray *multiple=g3BindingStagePlan(@[(id)secondAlias,(id)[FakeBinding new],(id)inactive],G3_AUX_NONE);
            const G3StagePlan *slots=[multiple[0] bytes];
            CHECK(slots && slots->firstConstant==0 && slots->ops[0].nextConstant==2 &&
                  slots->ops[2].nextConstant==slots->count);
            CHECK([screen bindStage:&reordered plan:multiple table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(!memcmp((void *)bound[0][2],guestB,16) && !((uint8_t *)bound[0][2])[47]);
            secondAlias.index=1;
            secondAlias.used=YES;
            secondAlias.access=MTLBindingAccessReadOnly;
            NSArray *remap=g3BindingStagePlan(@[(id)secondAlias],G3_AUX_NONE);
            memset(addressWrites,0,sizeof(addressWrites));
            CHECK([screen bindStage:&reordered plan:remap table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(addressWrites[1]==1 && !addressWrites[2] && !memcmp((void *)bound[0][1],guestB,16));
            uint32_t flatWords[16]={0};
            reordered.flat=flatWords;
            CHECK([screen bindStage:&reordered plan:remap table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(addressWrites[1]==2 && addressWrites[2]==1 && !memcmp((void *)bound[0][1],guestC,16));
            reordered.flat=NULL;
            // A direct reader of the same descriptor still needs its own address.
            FakeBinding *direct=[FakeBinding new];
            direct.name=@"input"; direct.index=2; direct.type=MTLBindingTypeBuffer;
            direct.used=YES; direct.access=MTLBindingAccessReadOnly;
            NSArray *both=g3BindingStagePlan(@[(id)secondAlias,(id)direct],G3_AUX_NONE);
            CHECK([screen bindStage:&reordered plan:both table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(addressWrites[2]==2 && bound[0][1]==bound[0][2]);
            G3Stage missing=reordered;
            missing.descriptors[0]=0x9999;
            CHECK(![screen bindStage:&missing plan:remap table:g_vt objects:objects set:(id)residency output:base]);
            // No shader inputs, no default AUX writes. A guest resource must
            // still be read even when the Metal reflection has zero entries.
            MTL4RenderPipelineDescriptor *solid=[d copy];
            solid.fragmentFunctionDescriptor=function(library,@"binding_solid");
            id<MTLRenderPipelineState> solidPSO=[compiler newRenderPipelineStateWithDescriptor:solid
                compilerTaskOptions:nil error:&error];
            NSArray *emptyPlan=g3BindingStagePlan(solidPSO.reflection.fragmentBindings,G3_AUX_NONE);
            CHECK(emptyPlan && !((const G3StagePlan *)[emptyPlan[0] bytes])->count);
            G3Stage empty={0};
            memset(addressWrites,0,sizeof(addressWrites));
            NSUInteger uploads=screen.snapshots.count;
            CHECK([screen bindStage:&empty plan:emptyPlan table:focusTable objects:objects set:(id)residency output:base]);
            CHECK(!addressWrites[0] && !addressWrites[25] && uploads==screen.snapshots.count);
            CHECK(![screen bindStage:&missing plan:emptyPlan table:focusTable objects:objects set:(id)residency output:base]);
            puts("PASS: direct and empty stage bindings");
            reordered.base=4; // the last alias now underflows the live base
            CHECK(![screen bindStage:&reordered plan:multiple table:g_vt objects:objects set:(id)residency output:base]);
            puts("PASS: inactive alias metadata");

            FakeBinding *spv=[FakeBinding new];
            spv.name=@"spvBufferAliasSet0Binding1"; spv.index=1; spv.type=MTLBindingTypeBuffer;
            spv.access=MTLBindingAccessReadWrite; spv.used=YES;
            NSArray *spvPlan=g3BindingStagePlan(@[(id<MTLBinding>)(id)spv],G3_AUX_NONE);
            G3Stage mapped=stage; mapped.mapped=YES;
            CHECK([screen bindStage:&mapped plan:spvPlan table:g_vt objects:objects set:(id)residency output:base]);
            uint64_t writable=bound[0][1],readOnly=bound[0][2];
            CHECK(writable && readOnly);
            CHECK([screen bindStage:&mapped plan:spvPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][1]!=writable && bound[0][2]==readOnly);
            generation+=2; // Same VA and bytes in a new mapping must miss.
            CHECK([screen bindStage:&mapped plan:spvPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][2]!=readOnly); readOnly=bound[0][2];
            guestB[5]^=0x10;
            CHECK([screen bindStage:&mapped plan:spvPlan table:g_vt objects:objects set:(id)residency output:base]);
            CHECK(bound[0][2]!=readOnly && !memcmp((void *)bound[0][2],guestB,16));
            mapped.mapped=NO;
            CHECK(![screen bindStage:&mapped plan:spvPlan table:g_vt objects:objects set:(id)residency output:base]);
            puts("PASS: mapped buffer alias");

            // A second stage uses the same plan with new texture/sampler objects.
            id<MTLTexture> first=texture2D(device), second=texture2D(device);
            id<MTLSamplerState> s1=[device newSamplerStateWithDescriptor:[MTLSamplerDescriptor new]];
            id<MTLSamplerState> s2=[device newSamplerStateWithDescriptor:[MTLSamplerDescriptor new]];
            CHECK(first && second && s1 && s2);
            G3Stage fs={0}; fs.images=1; fs.samplers=1; fs.imageAt[0]=8; fs.samplerAt[0]=16;
            G3MaterialGroups groups={0};
            NSData *identity=[NSData data];
            G3MaterialGroup *group=g3MaterialGroup(&groups,identity,&fs);
            CHECK(group && !groups.hits);
            group->states[0]=s1;
            CHECK(g3MaterialGroup(&groups,identity,&fs)->states[0]==s1 && groups.hits==1);
            fs.descriptors[19]=1;
            CHECK(!g3MaterialGroup(&groups,identity,&fs)->states[0] && groups.hits==1);
            fs.descriptors[19]=0;
            fs.descriptors[15]=1;
            CHECK(!g3MaterialGroup(&groups,identity,&fs)->states[0] && groups.hits==1);
            fs.descriptors[15]=0;
            fs.images=9;
            CHECK(!g3MaterialGroup(&groups,identity,&fs));
            fs.images=1;

            NSObject *fragmentTable=[NSObject new];
            screen.image=first; screen.sampler=s1;
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            const uint32_t *aux=(const uint32_t *)bound[1][0];
            CHECK(aux && aux[29]==0 && aux[30]==0 && aux[31]==0x40004 && aux[32]==0x40004);
            CHECK([objects containsObject:first] && [objects containsObject:s1] && [residency.allocations containsObject:first]);
            NSUInteger held=objects.count, registered=residency.allocations.count;
            reuseBinding=YES;
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            CHECK(held==objects.count && registered==residency.allocations.count);
            CHECK((const uint32_t *)bound[1][0]==aux);
            // A bound 4x4 image cannot override the screen-space coordinate
            // ratio, even with no preceding buffers and a warm table.
            MTLTextureDescriptor *target=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                width:960 height:540 mipmapped:NO];
            id<MTLTexture> output=[device newTextureWithDescriptor:target];
            CHECK(output && [screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:output]);
            const uint32_t *scene=(const uint32_t *)bound[1][0];
            CHECK(scene && scene!=aux && scene[31]==0x021c03c0 && scene[32]==0x021c03c0);
            CHECK(aux[31]==0x40004 && aux[32]==0x40004);
            for (unsigned i=0;i<128;i++) CHECK(!scene[33+i]);
            // A tagged output and a tagged sampled view have independent
            // dimensions. Both must invalidate a warm auxiliary upload.
            g3TagScene(output,(G3PlayExtent){1280,720});
            g3TagScene(first,(G3PlayExtent){8,8});
            fs.descriptors[fs.imageAt[0]+2]=7|(7<<14);
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:output]);
            const uint32_t *scaled=(const uint32_t *)bound[1][0];
            CHECK(scaled && scaled!=scene && scaled[31]==0x021c03c0 && scaled[32]==0x02d00500);
            CHECK(scaled[33]==0x00080008 && !scene[33]);
            // Unbind the remap without changing either output extent.
            fs.descriptors[fs.imageAt[0]+2]=0;
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:output]);
            const uint32_t *plain=(const uint32_t *)bound[1][0];
            CHECK(plain!=scaled && plain[31]==scaled[31] && plain[32]==scaled[32] && !plain[33]);
            fs.descriptors[fs.imageAt[0]+2]=7|(7<<14);
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:output]);
            CHECK(((const uint32_t *)bound[1][0])[33]==0x00080008);
            // A multisampled guest source can be exposed through a resolved
            // 2D view. Its pixel coordinates must stay in physical space.
            fs.descriptors[fs.imageAt[0]+3]=14u<<28;
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:output]);
            const uint32_t *ms=(const uint32_t *)bound[1][0];
            CHECK(ms && ms[31]==0x021c03c0 && ms[32]==ms[31] && !ms[33]);
            fs.descriptors[fs.imageAt[0]+3]=0;
            fs.descriptors[fs.imageAt[0]+2]=0;
            reuseBinding=NO;
            [objects removeAllObjects]; [residency.allocations removeAllObjects];
            screen.image=second; screen.sampler=s2;
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            CHECK([objects containsObject:second] && [objects containsObject:s2] && [residency.allocations containsObject:second]);
            CHECK(imageCalls==2 && samplerCalls==2);
            [objects removeAllObjects]; [residency.allocations removeAllObjects];
            screen.image=base; screen.feedbackCopy=first;
            CHECK([screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            CHECK(screen.copies==1 && [objects containsObject:first] && [residency.allocations containsObject:first]);
            puts("PASS: texture and sampler registration");

            // Only a true multisample input can bypass a color resolve.
            CHECK(!g3DirectFragmentImages([fragment[0] bytes]));
            d.fragmentFunctionDescriptor=function(library,@"binding_ms");
            id<MTLRenderPipelineState> msPipeline=[compiler newRenderPipelineStateWithDescriptor:d compilerTaskOptions:nil error:&error];
            CHECK(msPipeline && msPipeline.reflection);
            NSArray *msPlan=g3BindingStagePlan(msPipeline.reflection.fragmentBindings,G3_AUX_NONE);
            CHECK(msPlan && g3DirectFragmentImages([msPlan[0] bytes])==(1u<<4));

            // Real reflected fragment bindings on both sides of the old 12-slot limit.
            d.fragmentFunctionDescriptor=function(library,@"binding_wide");
            id<MTLRenderPipelineState> widePipeline=[compiler newRenderPipelineStateWithDescriptor:d compilerTaskOptions:nil error:&error];
            CHECK(widePipeline && widePipeline.reflection);
            int wideLayout=g3LiveAuxLayout(widePipeline.reflection.fragmentBindings,@"fragment",@"binding_wide");
            G3DrawPipeline *widePlans=g3MakeDrawPipeline(widePipeline,G3_AUX_NONE,wideLayout,&failedFragment);
            CHECK(widePlans && widePlans->state==widePipeline);
            NSArray *wideFragment=widePlans->fragmentPlan.storage;
            CHECK(((const G3StagePlan *)[wideFragment[0] bytes])->auxLayout==G3_AUX_GCN);
            const G3BindingOp *i12=findOp(wideFragment,@"image12"), *i15=findOp(wideFragment,@"image15");
            const G3BindingOp *s12=findOp(wideFragment,@"sampler12"), *s15=findOp(wideFragment,@"sampler15");
            CHECK(i12 && i15 && i12->index==12 && i15->index==15);
            CHECK(s12 && s15 && s12->index==12 && s15->index==15);
            G3Stage wideStage={0};
            // The resolved plan selects the GCN length table at buffer 0.
            wideStage.buffers=1;
            descriptor(wideStage.descriptors+180,0x1000);
            wideStage.bufferAt[0]=180;
            wideStage.images=wideStage.samplers=G3StageTextureLimit;
            for (unsigned i=0;i<G3StageTextureLimit;i++) {
                wideStage.imageAt[i]=i*8;
                wideStage.samplerAt[i]=G3StageTextureLimit*8+i*4;
            }
            CHECK(G3StageTextureLimit==16 && wideStage.samplerAt[15]+4<=G3LiveDescriptorWords);
            screen.image=first; screen.sampler=s1; imageSlots=samplerSlots=0;
            CHECK([screen bindStage:&wideStage plan:wideFragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            const uint32_t *native=(const uint32_t *)bound[1][0];
            CHECK(native && native[14]==16 && !native[31] && !native[32] && bound[1][25]==bound[1][0]+768);
            CHECK((imageSlots & ((1u<<12)|(1u<<15)))==((1u<<12)|(1u<<15)));
            CHECK((samplerSlots & ((1u<<12)|(1u<<15)))==((1u<<12)|(1u<<15)));
            wideStage.images=15;
            CHECK(![screen bindStage:&wideStage plan:wideFragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            wideStage.images=16; wideStage.samplers=15;
            CHECK(![screen bindStage:&wideStage plan:wideFragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            puts("PASS: native wide texture and sampler slots");
            d.fragmentFunctionDescriptor=function(library,@"binding_fragment");

            // A different real pipeline has a separate plan. Verify an
            // alternating lookup and the lifetime of an evicted entry.
            d.vertexFunctionDescriptor=function(library,@"binding_alternate");
            id<MTLRenderPipelineState> other=[compiler newRenderPipelineStateWithDescriptor:d compilerTaskOptions:nil error:&error];
            CHECK(other && other!=pipeline);
            G3DrawPipeline *otherPlans=g3MakeDrawPipeline(other,G3_AUX_NONE,G3_AUX_SCENE,&failedFragment);
            CHECK(otherPlans && otherPlans->state==other);
            CHECK(findOp(otherPlans->vertexPlan.storage,@"constant_alias_7") && !findOp(otherPlans->vertexPlan.storage,@"constant_alias_3"));
            CHECK(otherPlans->vertexPlan.bindings!=plans->vertexPlan.bindings);
            G3PsoResident resident;
            g3PsoResidentInit(&resident,sizeof(G3PipelineKey),2);
            G3PipelineKey a={.vs=1},b={.vs=2},live={.vs=1,.livePS=1};
            CHECK(g3PsoResidentPut(&resident,&a,(__bridge_retained void *)plans,dropDrawEntry,NULL,NULL));
            CHECK(g3PsoResidentPut(&resident,&b,(__bridge_retained void *)otherPlans,dropDrawEntry,NULL,NULL));
            CHECK((__bridge G3DrawPipeline *)g3PsoResidentGet(&resident,&a)==plans);
            CHECK((__bridge G3DrawPipeline *)g3PsoResidentGet(&resident,&b)==otherPlans);
            CHECK(!g3PsoResidentGet(&resident,&live));
            G3PipelineKey mesh=a;
            mesh.meshField[2]=1;
            CHECK(!g3PsoResidentGet(&resident,&mesh));
            mesh.meshField[2]=33;
            CHECK(!g3PsoResidentGet(&resident,&mesh));
            __weak PipelineSpy *weakKey=nil;
            __weak G3DrawPipeline *weakEntry=nil;
            __weak NSData *weakData=nil;
            @autoreleasepool {
                PipelineSpy *key=[PipelineSpy new];
                key.reflection=[ReflectionSpy new];
                key.reflection.vertexBindings=@[];
                key.reflection.fragmentBindings=@[];
                weakKey=key;
                G3DrawPipeline *owned=g3MakeDrawPipeline((id)key,G3_AUX_NONE,G3_AUX_NONE,&failedFragment);
                weakEntry=owned;
                weakData=owned->vertexPlan.storage[0];
                CHECK(owned && g3PsoResidentPut(&resident,&live,(__bridge_retained void *)owned,dropDrawEntry,NULL,NULL));
            }
            CHECK(!g3PsoResidentGet(&resident,&a) && g3PsoResidentGet(&resident,&b));
            @autoreleasepool {
                G3DrawPipeline *hit=(__bridge id)g3PsoResidentGet(&resident,&live);
                CHECK(hit && hit==weakEntry && hit->state==(id)weakKey);
                CHECK(weakData && hit->vertexPlan.bindings==weakData.bytes);
                CHECK(hit->vertexPlan.bindings->count==0 && hit->fragmentPlan.bindings->count==0);
            }
            g3PsoResidentDelete(&resident,&live,dropDrawEntry,NULL,NULL);
            CHECK(!weakEntry && !weakKey && !weakData);
            CHECK(g3PsoResidentPut(&resident,&a,(__bridge_retained void *)plans,dropDrawEntry,NULL,NULL));
            CHECK((__bridge G3DrawPipeline *)g3PsoResidentGet(&resident,&a)==plans);
            g3PsoResidentDestroy(&resident,dropDrawEntry);
            puts("PASS: pipeline plan cache");

            // Only the missing resolved scene slot may use guest memory.
            FakeBinding *input=[FakeBinding new];
            input.name=@"scene"; input.index=1; input.type=MTLBindingTypeTexture;
            input.textureType=MTLTextureType2D; input.access=MTLBindingAccessReadOnly; input.used=YES;
            G3CachedStage scenePlan=g3CacheStage(g3BindingStagePlan(@[(id)input],G3_AUX_NONE));
            G3Stage sceneStage={.images=2,.imageAt={0,8}};
            G3Draw draw={.vs=0x475a41468b1a1fbcULL,.ps=0x475a4146e3a74097ULL};
            screen.image=nil; screen.guestColor=first;
            [objects removeAllObjects]; [residency.allocations removeAllObjects];
            CHECK([screen bindStage:&sceneStage plan:&scenePlan disableFocus:NO reduceTextures:NO
                table:(id)fragmentTable objects:objects set:(id)residency output:base cached:&auxBlock
                grade:&(G3Grade){G3GradeOff} probe:NULL draw:&draw]);
            CHECK([objects containsObject:first] && [residency.allocations containsObject:first]);
            ++draw.ps;
            CHECK(![screen bindStage:&sceneStage plan:&scenePlan disableFocus:NO reduceTextures:NO
                table:(id)fragmentTable objects:objects set:(id)residency output:base cached:&auxBlock
                grade:&(G3Grade){G3GradeOff} probe:NULL draw:&draw]);

            MTLTextureDescriptor *three=[MTLTextureDescriptor new];
            three.textureType=MTLTextureType3D; three.pixelFormat=MTLPixelFormatRGBA8Unorm;
            three.width=three.height=three.depth=2;
            screen.image=[device newTextureWithDescriptor:three];
            CHECK(screen.image);
            CHECK(![screen bindStage:&fs plan:fragment table:(id)fragmentTable objects:objects set:(id)residency output:base]);
            FakeBinding *bad=[FakeBinding new];
            bad.name=@"ssbo_5"; bad.index=5; bad.type=MTLBindingTypeBuffer; bad.access=MTLBindingAccessReadWrite; bad.used=YES;
            NSArray *badPlan=g3BindingStagePlan(@[(id<MTLBinding>)(id)bad],G3_AUX_NONE);
            CHECK(![screen bindStage:&stage plan:badPlan table:g_vt objects:objects set:(id)residency output:base]);
            puts("PASS: invalid resources rejected");
            return 0;
        }
        fprintf(stderr,"macOS 26 or newer required\n");
        return 77;
    }
}
