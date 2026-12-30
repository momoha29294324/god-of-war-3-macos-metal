// SPDX-License-Identifier: GPL-2.0-or-later
// The production g3Address through g3LoadLayout is extracted into StageLayout.inc.
// Only g3Read is simulated: all recipes, batching and vertex bounds are real.
#import <Foundation/Foundation.h>
#include "PerfPhases.h"
#include <TargetConditionals.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>


#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); return NO; } } while (0)
#define PROGRAM UINT64_C(0x1122334455667788)
#define WORDS 512u

typedef struct { uintptr_t base; uint32_t words[WORDS]; size_t mappedBytes; } Guest;
typedef struct { uintptr_t address; size_t bytes; } Read;
static Guest memory[3];
static Read reads[128];
static unsigned readCount,batches;

static void resetMemory(void) {
    memset(memory,0,sizeof(memory));
    memory[0].base=0x1000; memory[1].base=0x3000; memory[2].base=UINT64_C(0x100005000);
    for (unsigned j=0;j<3;j++) {
        memory[j].mappedBytes=sizeof(memory[j].words);
        // Bits 12..14 remain zero so vertex attribute classes are stable.
        for (unsigned i=0;i<WORDS;i++) memory[j].words[i]=0xa0000000u+(j<<20)+i;
    }
    memset(reads,0,sizeof(reads));
    readCount=batches=0;
}

static BOOL g3Read(uintptr_t address,void *out,size_t bytes) {
    if (readCount<sizeof(reads)/sizeof(reads[0])) reads[readCount]=(Read){address,bytes};
    readCount++;
    for (unsigned i=0;i<3;i++) {
        Guest *guest=&memory[i];
        if (address>=guest->base && bytes && bytes<=guest->mappedBytes &&
            address-guest->base<=guest->mappedBytes-bytes) {
            memcpy(out,(const uint8_t *)guest->words+(address-guest->base),bytes);
            return YES;
        }
    }
    return NO;
}

#include "MetalStageReads.h"
unsigned runtime_memory_metal_stage(const G3StageRead *spans,unsigned count) {
    ++batches;
    for (unsigned i=0;i<count;i++)
        if (!g3Read(spans[i].address,spans[i].out,spans[i].bytes)) return i;
    return count;
}
#include "StageLayout.inc"
static BOOL g3Layout(NSData *recipe,uint64_t program,const uint32_t *ud,G3Stage *stage,
                     const uint8_t *fetch,const char **failure) {
    G3LayoutPlan plan;
    BOOL ok=g3CompileLayout(recipe,program,&plan);
    return g3LoadLayout(ok ? &plan : NULL,ud,stage,fetch,failure);
}

typedef struct { uint8_t kind,slot; uint16_t start; } Row;
typedef struct { uint8_t slot,start; } Attr;

static NSMutableData *recipe(const char *magic,const Row *rows,unsigned n,const Attr *attrs,unsigned a) {
    NSMutableData *result=[NSMutableData dataWithLength:16+n*4+a*10];
    uint8_t *p=result.mutableBytes;
    memcpy(p,magic,4);
    uint64_t id=PROGRAM;
    memcpy(p+4,&id,8);
    p[12]=16; p[13]=(uint8_t)n; p[14]=3; p[15]=(uint8_t)a;
    for (unsigned i=0;i<n;i++) {
        uint8_t *r=p+16+i*4;
        r[0]=rows[i].kind; r[1]=rows[i].slot;
        r[2]=(uint8_t)rows[i].start; r[3]=(uint8_t)(rows[i].start>>8);
    }
    uint8_t *attributes=p+16+n*4;
    for (unsigned i=0;i<a;i++) {
        uint8_t *r=attributes+9*i;
        r[0]=(uint8_t)i; r[3]=attrs[i].slot; r[4]=attrs[i].start;
    }
    return result;
}

static void userData(uint32_t *ud) {
    memset(ud,0,16*sizeof(*ud));
    ud[2]=(uint32_t)memory[0].base;
    ud[4]=(uint32_t)memory[0].base; // distinct slot, same guest address
    ud[6]=(uint32_t)memory[2].base; ud[7]=0xabc00001; // upper address byte is 1
    ud[8]=0xabcdef01; ud[9]=0xabcdef02; ud[10]=0xabcdef03; ud[11]=0xabcdef04;
    ud[12]=0x12345601; ud[13]=0x12345602; ud[14]=0x12345603; ud[15]=0x12345604;
}

static BOOL testDistortionOrder(void) {
    resetMemory();
    uint32_t ud[16];
    userData(ud);
    // Two equally typed images. The compiler samples the table first.
    const Row order[]={{0,2,12},{1,2,0},{1,255,4},{2,2,8},{2,255,12}};
    NSMutableData *data=recipe("G3L2",order,5,NULL,0);
    G3Stage stage={0};
    CHECK(g3Layout(data,PROGRAM,ud,&stage,NULL,NULL));
    CHECK(stage.descriptors[stage.imageAt[0]]==memory[0].words[0]);
    CHECK(stage.descriptors[stage.samplerAt[0]]==memory[0].words[8]);
    CHECK(stage.descriptors[stage.imageAt[1]]==ud[4]);
    CHECK(stage.descriptors[stage.samplerAt[1]]==ud[12]);
    CHECK(stage.descriptors[stage.bufferAt[0]]==memory[0].words[12]);

    // Sampler and image sources have independent orders.
    const Row other[]={{1,255,4},{1,2,0},{2,2,8},{2,255,12}};
    stage=(G3Stage){0};
    CHECK(g3Layout(recipe("G3L2",other,4,NULL,0),PROGRAM,ud,&stage,NULL,NULL));
    CHECK(stage.descriptors[stage.imageAt[0]]==ud[4]);
    CHECK(stage.descriptors[stage.samplerAt[0]]==memory[0].words[8]);
    memcpy(data.mutableBytes,"GSR2",4);
    stage=(G3Stage){0};
    CHECK(!g3Layout(data,PROGRAM,ud,&stage,NULL,NULL));
    return YES;
}

static BOOL testContiguous(void) {
    Row rows[36];
    unsigned start=0;
    for (unsigned i=0;i<36;i++) {
        unsigned kind=i%3;
        rows[i]=(Row){(uint8_t)kind,2,(uint16_t)start};
        start+=kind==1 ? 8 : 4;
    }
    CHECK(start==192);
    for (unsigned pass=0;pass<2;pass++) {
        resetMemory();
        uint32_t ud[16]; userData(ud);
        G3Stage stage={0};
        NSData *data=recipe(pass ? "G3P2" : "G3L2",rows,36,NULL,0);
        CHECK(g3Layout(data,PROGRAM,ud,&stage,NULL,NULL));
        CHECK(stage.mapped && stage.base==3);
        CHECK(stage.buffers==12 && stage.images==12 && stage.samplers==12);
        CHECK(stage.vertexSGPR==-1 && stage.instanceSGPR==-1);
        CHECK(readCount==1 && reads[0].address==memory[0].base && reads[0].bytes==192*4);
        CHECK(!memcmp(stage.descriptors,memory[0].words,192*4));
        for (unsigned i=0;i<12;i++) {
            CHECK(stage.bufferAt[i]==16*i && stage.imageAt[i]==16*i+4 && stage.samplerAt[i]==16*i+12);
        }
    }
    puts("PASS: contiguous descriptors");
    return YES;
}

static BOOL testBoundaries(void) {
    resetMemory();
    uint32_t ud[16]; userData(ud);
    Row rows[]={{0,2,0},{1,2,4},{2,2,12},{0,2,20},{0,4,24},{0,255,8},{2,4,28}};
    G3Stage stage={0};
    CHECK(g3Layout(recipe("G3L2",rows,7,NULL,0),PROGRAM,ud,&stage,NULL,NULL));
    CHECK(readCount==4 && batches==1);
    CHECK(reads[0].address==memory[0].base && reads[0].bytes==64);
    CHECK(reads[1].address==memory[0].base+80 && reads[1].bytes==16);
    CHECK(reads[2].address==memory[0].base+96 && reads[2].bytes==16);
    CHECK(reads[3].address==memory[0].base+112 && reads[3].bytes==16);
    CHECK(!memcmp(stage.descriptors,memory[0].words,64));
    CHECK(!memcmp(stage.descriptors+16,memory[0].words+20,16));
    CHECK(!memcmp(stage.descriptors+20,memory[0].words+24,16));
    CHECK(!memcmp(stage.descriptors+24,ud+8,16));
    CHECK(!memcmp(stage.descriptors+28,memory[0].words+28,16));
    CHECK(stage.buffers==4 && stage.images==1 && stage.samplers==2);
    CHECK(stage.bufferAt[0]==0 && stage.bufferAt[1]==16 && stage.bufferAt[2]==20 && stage.bufferAt[3]==24);
    CHECK(stage.imageAt[0]==4 && stage.samplerAt[0]==12 && stage.samplerAt[1]==28);

    resetMemory(); userData(ud); memset(&stage,0,sizeof(stage));
    Row reversed[]={{0,2,0},{0,2,8},{0,2,4},{1,255,8},{0,6,0}};
    CHECK(g3Layout(recipe("G3P2",reversed,5,NULL,0),PROGRAM,ud,&stage,NULL,NULL));
    CHECK(readCount==4 && reads[0].address==memory[0].base && reads[1].address==memory[0].base+32);
    CHECK(reads[2].address==memory[0].base+16 && reads[3].address==memory[2].base);
    CHECK(!memcmp(stage.descriptors+12,ud+8,32));
    CHECK(!memcmp(stage.descriptors+20,memory[2].words,16));
    Attr attr={6,8};
    const char *detail=NULL;
    memory[2].mappedBytes=16;
    unsigned prior=batches;
    CHECK(!g3Layout(recipe("G3P2",reversed,5,&attr,1),PROGRAM,ud,&stage,NULL,&detail));
    CHECK(batches==prior+1 && detail && !strcmp(detail,"attribute-unmapped"));
    memory[2].mappedBytes=0;
    CHECK(!g3Layout(recipe("G3P2",reversed,5,&attr,1),PROGRAM,ud,&stage,NULL,&detail));
    CHECK(detail && !strcmp(detail,"descriptor-unmapped"));
    puts("PASS: boundaries and inline descriptors");
    return YES;
}

static BOOL testAttributes(void) {
    uint32_t ud[16];
    Attr attrs[12];
    for (unsigned i=0;i<12;i++) attrs[i]=(Attr){2,(uint8_t)(4*i)};
    G3Stage stage;
    for (unsigned pass=0;pass<2;pass++) {
        resetMemory(); userData(ud); memset(&stage,0,sizeof(stage));
        CHECK(g3Layout(recipe(pass ? "G3P2" : "G3L2",NULL,0,attrs,12),PROGRAM,ud,&stage,NULL,NULL));
        CHECK(stage.attributeCount==12 && !stage.incompatible);
        CHECK(readCount==1 && reads[0].address==memory[0].base && reads[0].bytes==12*16);
        CHECK(!memcmp(stage.attributes,memory[0].words,12*16));
    }

    resetMemory(); userData(ud); memset(&stage,0,sizeof(stage));
    Attr mixed[]={{2,0},{2,4},{2,12},{4,16},{4,24},{4,20}};
    CHECK(g3Layout(recipe("G3L2",NULL,0,mixed,6),PROGRAM,ud,&stage,NULL,NULL));
    CHECK(readCount==5);
    CHECK(reads[0].address==memory[0].base && reads[0].bytes==32);
    CHECK(reads[1].address==memory[0].base+48 && reads[1].bytes==16);
    CHECK(reads[2].address==memory[0].base+64 && reads[2].bytes==16);
    CHECK(reads[3].address==memory[0].base+96 && reads[3].bytes==16);
    CHECK(reads[4].address==memory[0].base+80 && reads[4].bytes==16);
    for (unsigned i=0;i<6;i++) CHECK(!memcmp(stage.attributes[i],memory[0].words+mixed[i].start,16));

    resetMemory(); userData(ud); memset(&stage,0,sizeof(stage));
    Attr paired[]={{2,0},{2,4}};
    uint8_t fetch[5+2*9]={0}; fetch[4]=2;
    CHECK(g3Layout(recipe("G3L2",NULL,0,paired,2),PROGRAM,ud,&stage,fetch,NULL));
    CHECK(stage.incompatible && readCount==1);
    G3LayoutPlan primary,variant;
    CHECK(g3CompileLayout(recipe("G3L2",NULL,0,paired,2),PROGRAM,&primary));
    variant=primary;
    variant.classes[0]=2;
    CHECK(g3SameLayoutReads(&primary,&variant));
    CHECK(!g3InputsMatch(&variant,&stage,NULL));
    CHECK(g3InputsMatch(&primary,&stage,NULL));
    // Fetch selectors differ even though the two programs read the exact
    // same descriptors. Compare against the snapshot without a second read.
    fetch[10]=3;
    fetch[19]=7;
    CHECK(g3InputsMatch(&variant,&stage,fetch) && readCount==1);
    memory[0].words[3]^=1;
    CHECK(g3InputsMatch(&variant,&stage,fetch));
    G3Stage fresh={0};
    CHECK(g3LoadLayout(&variant,ud,&fresh,fetch,NULL) && fresh.incompatible && readCount==2);
    variant.attribute[0].slot=4; // currently aliases slot 2
    CHECK(!g3SameLayoutReads(&primary,&variant));
    variant=primary;
    variant.attribute[0].start++;
    CHECK(!g3SameLayoutReads(&primary,&variant));
    fetch[4]=1;
    CHECK(!g3InputsMatch(&primary,&stage,fetch));
    memset(&stage,0,sizeof(stage)); readCount=0;
    CHECK(!g3Layout(recipe("G3L2",NULL,0,paired,2),PROGRAM,ud,&stage,fetch,NULL));
    CHECK(readCount==0);
    puts("PASS: attributes");
    return YES;
}

typedef struct { uint64_t before; G3Stage stage; uint64_t after; } Guarded;
static BOOL rejected(NSData *data,const uint32_t *ud,uint64_t program) {
    Guarded g={.before=UINT64_C(0x123456789abcdef0),.after=UINT64_C(0xfedcba9876543210)};
    BOOL ok=g3Layout(data,program,ud,&g.stage,NULL,NULL);
    return !ok && g.before==UINT64_C(0x123456789abcdef0) && g.after==UINT64_C(0xfedcba9876543210);
}

static BOOL testInvalid(void) {
    resetMemory(); uint32_t ud[16]; userData(ud);
    Row row[]={{0,2,0},{1,2,4}};
    NSMutableData *data=recipe("G3L2",row,2,NULL,0);
    CHECK(rejected(data,ud,PROGRAM+1));
    CHECK(rejected([data subdataWithRange:NSMakeRange(0,data.length-1)],ud,PROGRAM));
    uint8_t *p=data.mutableBytes; p[12]=15;
    CHECK(rejected(data,ud,PROGRAM));
    p[12]=16; p[16]=3; CHECK(rejected(data,ud,PROGRAM));
    p[16]=0; p[17]=15; CHECK(rejected(data,ud,PROGRAM));
    p[17]=255; p[18]=13; CHECK(rejected(data,ud,PROGRAM));
    p[16]=1; p[18]=9; CHECK(rejected(data,ud,PROGRAM));
    Row large[37]; unsigned start=0;
    for (unsigned i=0;i<37;i++) {
        unsigned kind=i%3; large[i]=(Row){(uint8_t)kind,2,(uint16_t)start};
        start+=kind==1 ? 8 : 4;
    }
    G3LayoutPlan full;
    CHECK(g3CompileLayout(recipe("G3P2",large,36,NULL,0),PROGRAM,&full));
    CHECK(full.resourceReads==1 && full.resource[0].words==192);
    CHECK(rejected(recipe("G3P2",large,37,NULL,0),ud,PROGRAM));
    resetMemory(); memory[0].mappedBytes=32; userData(ud);
    CHECK(rejected(recipe("G3L2",row,2,NULL,0),ud,PROGRAM));
    CHECK(readCount==1 && reads[0].bytes==48);
    resetMemory(); userData(ud); ud[2]=0;
    CHECK(rejected(recipe("G3L2",row,2,NULL,0),ud,PROGRAM));

    resetMemory(); userData(ud);
    Attr attrs[13]; for (unsigned i=0;i<13;i++) attrs[i]=(Attr){2,(uint8_t)(4*i)};
    CHECK(rejected(recipe("G3L2",NULL,0,attrs,13),ud,PROGRAM));
    data=recipe("G3L2",NULL,0,attrs,2); p=data.mutableBytes;
    p[16+9]=8; CHECK(rejected(data,ud,PROGRAM)); // wrong attribute ordinal
    p[16+9]=1; p[16+9+3]=15; CHECK(rejected(data,ud,PROGRAM));
    p[16+9+3]=2; p[16+9+5]=1; CHECK(rejected(data,ud,PROGRAM));
    resetMemory(); userData(ud); memory[0].mappedBytes=16;
    CHECK(rejected(recipe("G3L2",NULL,0,attrs,2),ud,PROGRAM));
    CHECK(readCount==1 && reads[0].bytes==32);
    puts("PASS: invalid and unmapped");
    return YES;
}

static BOOL testFresh(void) {
    resetMemory(); uint32_t ud[16]; userData(ud);
    Row rows[]={{0,2,0},{0,2,4}};
    NSData *data=recipe("G3L2",rows,2,NULL,0);
    G3Stage first={0},second={0};
    G3LayoutPlan plan;
    CHECK(g3CompileLayout(data,PROGRAM,&plan));
    G3LayoutPlan alternate=plan;
    alternate.resource[0].start++;
    CHECK(!g3SameLayoutReads(&plan,&alternate));
    alternate=plan;
    alternate.bufferAt[1]=0;
    CHECK(!g3SameLayoutReads(&plan,&alternate));
    CHECK(g3LoadLayout(&plan,ud,&first,NULL,NULL) && readCount==1);
    memory[0].words[0]=0x12340001; memory[0].words[4]=0x12340002;
    CHECK(g3LoadLayout(&plan,ud,&second,NULL,NULL) && readCount==2);
    CHECK(first.descriptors[0]!=second.descriptors[0] && first.descriptors[4]!=second.descriptors[4]);
    CHECK(second.descriptors[0]==0x12340001 && second.descriptors[4]==0x12340002);
    CHECK(reads[0].bytes==32 && reads[1].bytes==32);

    resetMemory(); userData(ud);
    Attr attrs[]={{2,0},{2,4}};
    data=recipe("G3L2",NULL,0,attrs,2);
    memset(&first,0,sizeof(first)); memset(&second,0,sizeof(second));
    CHECK(g3CompileLayout(data,PROGRAM,&plan));
    CHECK(g3LoadLayout(&plan,ud,&first,NULL,NULL) && readCount==1);
    memory[0].words[0]=0x23450001; memory[0].words[4]=0x23450002;
    CHECK(g3LoadLayout(&plan,ud,&second,NULL,NULL) && readCount==2);
    CHECK(first.attributes[0][0]!=second.attributes[0][0] && first.attributes[1][0]!=second.attributes[1][0]);
    CHECK(second.attributes[0][0]==0x23450001 && second.attributes[1][0]==0x23450002);
    CHECK(reads[0].bytes==32 && reads[1].bytes==32);
    puts("PASS: fresh guest data");
    return YES;
}

// Scalar oracle is the previous production semantics, independent of the
// new min/max implementation. Values beyond its bounded test arrays are not read.
static int reference(const void *indices,uint32_t size,uint32_t count,uint32_t offset,uint32_t *last) {
    if (!count || !last) return 0;
    int64_t end;
    if (indices) {
        if (size!=2 && size!=4) return 0;
        uint32_t hi=0,lo=UINT32_MAX;
        for (uint32_t i=0;i<count;i++) {
            uint32_t index=size==2 ? ((const uint16_t *)indices)[i] : ((const uint32_t *)indices)[i];
            if (index>hi) hi=index;
            if (index<lo) lo=index;
        }
        if ((int64_t)lo+(int32_t)offset<0) return 0;
        end=(int64_t)hi+(int32_t)offset;
    } else end=(int64_t)offset+count-1;
    if (end>=0x100000) return 0;
    *last=(uint32_t)end;
    return 1;
}

static BOOL checkLast(const void *indices,uint32_t size,uint32_t count,uint32_t offset) {
    uint32_t expected=0x12345678,actual=0x12345678;
    int e=reference(indices,size,count,offset,&expected);
    int a=g3LastVertex(indices,size,count,offset,&actual);
    CHECK(e==a && expected==actual);
    return YES;
}

static BOOL testVertex(void) {
    uint16_t small[257]; uint32_t wide[257];
    uint32_t seed=0x12345678;
    for (unsigned i=0;i<257;i++) {
        seed=seed*1664525u+1013904223u;
        small[i]=(uint16_t)(seed>>16);
        wide[i]=seed&0x1ffffu;
    }
    const unsigned lengths[]={0,1,2,3,4,7,8,15,16,31,32,63,64,127,128,257};
    const uint32_t offsets[]={0,1,51,(uint32_t)-7,(uint32_t)-65535,0xfffff,0x100000,INT32_MAX,0x80000000u};
    for (unsigned i=0;i<sizeof(lengths)/sizeof(lengths[0]);i++) {
        for (unsigned j=0;j<sizeof(offsets)/sizeof(offsets[0]);j++) {
            CHECK(checkLast(small,2,lengths[i],offsets[j]));
            CHECK(checkLast(wide,4,lengths[i],offsets[j]));
            CHECK(checkLast(NULL,0,lengths[i],offsets[j]));
        }
    }
    const uint32_t high[]={0x80000000u,0x80000003u};
    uint32_t result=99;
    // The last partial vector must see live index updates and ignore the
    // element just beyond count. Use addresses offset by one element.
    uint16_t narrowTail[68]={0};
    narrowTail[66]=UINT16_MAX;
    CHECK(g3LastVertex(narrowTail+1,2,65,17,&result) && result==17);
    narrowTail[65]=UINT16_MAX;
    CHECK(g3LastVertex(narrowTail+1,2,65,17,&result) && result==UINT16_MAX+17u);
    uint32_t wideTail[68]={0};
    wideTail[66]=UINT32_MAX;
    wideTail[65]=0xffffe;
    CHECK(g3LastVertex(wideTail+1,4,65,1,&result) && result==0xfffff);
    wideTail[65]=UINT32_MAX;
    CHECK(!g3LastVertex(wideTail+1,4,65,1,&result));
    CHECK(g3LastVertex(high,4,2,0x80000000u,&result) && result==3);
    CHECK(!g3LastVertex(high,4,2,0x7fffffffu,&result));
    const uint32_t negativeBase[]={6,7,65536};
    CHECK(g3LastVertex(negativeBase,4,3,(uint32_t)-6,&result) && result==65530);
    CHECK(!g3LastVertex(negativeBase,4,3,(uint32_t)-7,&result));
    uint16_t edge[]={0,1};
    CHECK(g3LastVertex(edge,2,2,0xffffe,&result) && result==0xfffff);
    CHECK(!g3LastVertex(edge,2,2,0xfffff,&result));
    CHECK(!g3LastVertex(edge,1,2,0,&result) && !g3LastVertex(edge,3,2,0,&result));
    CHECK(!g3LastVertex(edge,8,2,0,&result) && !g3LastVertex(edge,0,2,0,&result));
    CHECK(!g3LastVertex(edge,2,2,0,NULL));
    CHECK(!g3LastVertex(edge,2,(uint32_t)INT32_MAX+1u,0,&result));
    CHECK(checkLast(NULL,4,UINT32_MAX,UINT32_MAX));
    puts("PASS: vertex bounds");
    return YES;
}

int main(void) {
    @autoreleasepool {
        return testDistortionOrder() && testContiguous() && testBoundaries() && testAttributes() && testInvalid() &&
               testFresh() && testVertex() ? 0 : 1;
    }
}
