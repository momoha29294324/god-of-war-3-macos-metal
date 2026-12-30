// SPDX-License-Identifier: GPL-2.0-or-later
#include "OutputPass.h"
#include "GradeFetch.h"
#include "Exposure.h"
#include <assert.h>
#include <math.h>

static void grade(void) {
    uint32_t context[0x200]={0};
    G3Draw d={.vs=0xa8c2265f3167b1ca,.ps=0xa8c2265fd27a6203,.width=1280,.height=720,
              .index_count=3,.instances=1,.context=context,.address=0x123400};
    float vp[]={640,640,-360,360};
    uint32_t scene[]={0x1234,0xa00000,0xb3c4ff,0x94a00f2e,0x9fe000,0,0,0};
    uint32_t lut[]={0,0xa00000,0x7c01f,0xa4800fac,0x3e01f};
    uint32_t sampler[]={0x12,0,0x2500000,0};
    assert(g3GradeDraw(&d,vp,scene,sampler,lut));
    for (unsigned i=0;i<8;++i) {
        scene[i]^=1;
        assert(!g3GradeDraw(&d,vp,scene,sampler,lut));
        scene[i]^=1;
    }
    sampler[2]^=1<<20;
    assert(!g3GradeDraw(&d,vp,scene,sampler,lut));
    sampler[2]^=1<<20;
    vp[3]+=0.5f;
    assert(!g3GradeDraw(&d,vp,scene,sampler,lut));
    vp[3]-=0.5f;
    d.instances=2;
    assert(!g3GradeDraw(&d,vp,scene,sampler,lut));
    float v[3][5]={{-1,3,1,0,-1},{3,-1,1,2,1},{-1,-1,1,0,1}};
    assert(g3GradeStream(v,20,0) && g3GradeStream(&v[0][3],20,1));
    v[1][3]+=1.f/1280;
    v[0][2]=0;
    assert(!g3GradeStream(v,20,0) && !g3GradeStream(&v[0][3],20,1));
    float m[]={1,0,0,0, 0,1,0,0, 0,0,1,1, 0,0,0,0};
    assert(g3GradeTransform(m,sizeof(m)) && !g3GradeTransform(m,sizeof(m)-4));
    m[12]=0.001f;
    assert(!g3GradeTransform(m,sizeof(m)));
}

static void output_pass(void) {
    uint32_t words[]={0x80000000,0xc0001000,0,0xc0016900,0x318,0,0xc0012d00,4,2};
    assert(g3PostDrawAhead(words,9,4));
    for (unsigned n=0;n<9;++n) assert(!g3PostDrawAhead(words,n,4));
    for (unsigned op=0;op<256;++op) {
        words[3]=0xc0010000|(op<<8);
        assert(g3PostDrawAhead(words,9,4)==(op==0x10 || op==0x69 || op==0x76 || op==0x79));
    }
    words[3]=0xc0016901;
    assert(!g3PostDrawAhead(words,9,4));
    words[3]&=~1u;
    words[4]=0x400;
    assert(!g3PostDrawAhead(words,9,4));
    words[4]=0;
    words[6]|=1;
    assert(!g3PostDrawAhead(words,9,4));
    words[6]&=~1u;
    words[7]=3;
    assert(!g3PostDrawAhead(words,9,4));
    G3Draw fill={.address=256,.width=1280,.height=720,.color_samples=1,.format=0x28e28,
                 .vs=0x2bde139b2d7fe5be,.ps=0x2bde139bde4ef56e};
    assert(!g3PostDrawAhead(words,9,3));
    words[4]=0x31c;
    words[5]=0x28e28;
    assert(g3PostDrawAhead(words,9,3));
    uint32_t edits[]={0xc0026900,0x31b,0,0x28e28,0xc0016900,0x31c,0x28828,0xc0012d00,3,2};
    assert(!g3PostDrawAhead(edits,10,3));
    edits[5]=0x31d;
    assert(g3PostDrawAhead(edits,10,3));
    for (unsigned n=0;n<9;++n) assert(!g3PostDrawAhead(words,n,3));
    words[6]|=1;
    assert(!g3PostDrawAhead(words,9,3));
    words[6]&=~1u;
    words[3]=0xc0014600;
    assert(!g3PostDrawAhead(words,9,3));
    uint32_t two[]={0xc0017900,0x242,0x11,0xc0012d00,3,2,0xc0016900,0x31c,0x28e28,0xc0012d00,3,2};
    assert(g3ParticleFillsAhead(two,12));
    for (unsigned n=0;n<12;n++) assert(!g3ParticleFillsAhead(two,n));
    for (unsigned i=0;i<12;i+=3) {
        two[i]|=1;
        assert(!g3ParticleFillsAhead(two,12));
        two[i]&=~1u;
    }
    two[4]=4;
    assert(!g3ParticleFillsAhead(two,12));
    two[4]=3;
    two[8]=0x28828;
    assert(!g3ParticleFillsAhead(two,12));
    two[8]=0x28e28;
    two[0]=0xc0014600;
    assert(!g3ParticleFillsAhead(two,12));
    G3Draw first=fill;
    first.format=0x28828;
    assert(!g3FillPair(&first,&fill));
    first.address=512;
    assert(g3FillPair(&first,&fill));
    assert(!g3FillPair(&fill,&first));
    G3Draw black=fill;
    black.width=640; black.height=360;
    assert(g3ParticleFill(&black));
    for (unsigned i=0;i<4;i++) {
        black.color[i]=1;
        assert(!g3ParticleFill(&black));
        black.color[i]=0;
    }
    black.height++;
    assert(!g3ParticleFill(&black));
    G3Draw bad=fill;
    bad.height++;
    assert(!g3FillPair(&first,&bad));
    bad=fill; bad.color_samples=2;
    assert(!g3FillPair(&first,&bad));
    bad=fill; bad.color_source=first.address;
    assert(!g3FillPair(&first,&bad));
    bad=fill; bad.gpu_predicate=1;
    assert(!g3FillPair(&first,&bad));
    bad=fill; bad.post_blend=1;
    assert(!g3FillPair(&first,&bad));
    bad=fill; bad.ps++;
    assert(!g3FillPair(&first,&bad));
    G3Draw strip=fill;
    strip.vs=0x6d2dc8a4d84593a1;
    strip.ps=0x6d2dc8a47f6d9c23;
    strip.vertex_count=4;
    strip.color_source=512;
    for (unsigned i=0;i<4;++i) {
        strip.vertices[5*i]=i>=2 ? 1 : -1;
        strip.vertices[5*i+1]=i&1 ? 1 : -1;
    }
    assert(g3OutputPair(&fill,&strip));
    strip.color_source=256;
    assert(!g3OutputPair(&fill,&strip));
    strip.color_source=512;
    strip.address=768;
    assert(!g3OutputPair(&fill,&strip));
    strip.address=256;
    strip.vertices[1]=-.75f;
    assert(!g3OutputPair(&fill,&strip));
}

static void exposure(void) {
    uint32_t words[]={0xc0001000,0,0xc0004600,0x716,0xc0055800,0x86c47fc0,0,0,0,0,0,
                      0xc0017600,0x10,0,0xc0002f00,1,0xc0012d00,3,2};
    const unsigned length=sizeof(words)/sizeof(*words);
    assert(g3ExposureAhead(words,length));
    for (unsigned i=0;i<length;i++) assert(!g3ExposureAhead(words,i));
    for (unsigned i=0;i<256;++i) {
        words[0]=0xc0000000u|(i<<8);
        assert(g3ExposureAhead(words,length)==(i==0x10));
    }
    words[0]=0xc0001000;
    for (unsigned i=0;i<length;i++) {
        if (i==1 || (i>=6 && i<=10) || i==12 || i==13) continue;
        words[i]^=1;
        assert(!g3ExposureAhead(words,length));
        words[i]^=1;
    }
    words[3]=0x139;
    assert(!g3ExposureAhead(words,length));
    G3Draw first={.format=0x61714,.address=0x2000,.color_source=0x1000,.tex_format=0x1c5,
        .color_samples=1,.width=8,.height=9,.tex_width=40,.tex_height=45,.point_sample=1,
        .vertex_count=3,.vertex_bytes=64,.vertices={-1,3,1,0,2, 3,-1,1,2,0, -1,-1,1,0,0},
        .vs=0xd0e33fa65087a0e7,.ps=0xd0e33fa6e9381f8f};
    for (unsigned i=0;i<4;i++) first.vertex_params[5*i]=0x3f800000;
    G3Draw last=first;
    last.width=last.height=1;
    last.tex_width=8;
    last.tex_height=9;
    last.address=0x3000;
    last.color_source=first.address;
    last.vs=0x7c0bee175087a0e7;
    last.ps=0x7c0bee17cbe29a81;
    assert(g3ExposurePair(&first,&last));
    G3Draw bad=last;
    bad.vertex_count=2;
    assert(!g3ExposurePair(&first,&bad));
    bad=last;
    bad.address=first.color_source;
    assert(!g3ExposurePair(&first,&bad));
    bad=last;
    bad.vertex_params[0]^=1;
    assert(!g3ExposurePair(&first,&bad));
    bad=last;
    bad.point_sample=0;
    assert(!g3ExposurePair(&first,&bad));
    first.vertices[4]=1;
    assert(!g3ExposurePair(&first,&last));
}

int main(void) {
    exposure();
    output_pass();
    grade();
    G3Draw d={.width=1280,.height=720,.vs=0x2bde139b2d7fe5be,.ps=0x2bde139bde4ef56e};
    assert(g3PostCoverage(&d)==G3FillColor);
#define REJECT(field, value) do { G3Draw x=d; x.field=value; assert(!g3PostCoverage(&x)); } while (0)
    REJECT(texture,(const uint8_t *)"a");
    REJECT(post_blend,1);
    REJECT(post_inputs,2);
    REJECT(second,1);
    REJECT(gpu_predicate,1);
    REJECT(samples_passed,1);
    REJECT(context,d.color);
    REJECT(vertex_count,2);
    REJECT(ps,d.ps ^ 1);
    REJECT(vs,d.vs ^ 1);
    d=(G3Draw){.width=640,.height=360,.vs=0x29966d1b47a9adb1,.ps=0x29966d1be34790b4,
               .input_z=1,.output_z=2,.input_stencil=3,.vertices={-1,1,-1,-3,3,1}};
    assert(g3PostCoverage(&d)==G3MotionColor);
    assert(g3DirectDepth(&d,true,false));
    assert(!g3DirectDepth(&d,false,false));
    assert(!g3DirectDepth(&d,true,true));
    G3Draw alias=d;
    alias.output_z=d.input_z;
    assert(!g3DirectDepth(&alias,true,false));
    REJECT(input_stencil,0);
    REJECT(vertices[3],-2.99f);
    REJECT(vertices[5],NAN);
    d=(G3Draw){.width=1280,.height=720,.vs=0x782d705b3a537165,.ps=0x782d705bc1c01219,
               .input_z=1,.output_z=2,.vertices={-3,-1,1,3,1,-1}};
    assert(g3PostCoverage(&d)==G3DepthColor);
    assert(g3DirectDepth(&d,true,false));
    G3Draw unknown=d;
    unknown.ps^=1;
    assert(!g3DirectDepth(&unknown,true,false));
    REJECT(input_stencil,1);
    REJECT(output_z,0);
    REJECT(vertices[1],0);
    d=(G3Draw){.width=1280,.height=720,.vs=0x6d2dc8a4d84593a1,.ps=0x6d2dc8a47f6d9c23,
               .color_source=1,.vertex_count=4,.vertices={-1,-1,1,0,0,-1,1,1,0,0,1,-1,1,0,0,1,1,1,0,0}};
    assert(g3PostCoverage(&d)==G3OutputColor);
    REJECT(vertices[2],NAN);
    REJECT(vertices[7],1.01f);
    REJECT(vertices[6],.75f);
    REJECT(vertices[15],-1);
    REJECT(vertex_count,3);
    REJECT(vertex_bytes,64);

    uint32_t c[0x400]={0};
    g3ResetDrawScissors(c);
    c[0x8e]=c[0x8f]=15;
    float vp[]={640,640,-360,360,1,0};
    d=(G3Draw){.context=c,.width=1280,.height=720,.index_count=3,.instances=1,
               .vs=0x1b4f84d156d7530b,.ps=0x1b4f84d1cc5f5f9e};
    assert(g3GeometryCoverage(&d,vp,false)==G3FilterColor);
    d.instances=2;
    assert(!g3GeometryCoverage(&d,vp,false));
    d.instances=1;
    d.vs=0x6bd6064f77985107;
    d.ps=0x6bd6064f26080ea8;
    assert(g3GeometryCoverage(&d,vp,false)==G3RayColor);
    c[0x205]=2;
    assert(!g3GeometryCoverage(&d,vp,false));
    c[0x205]=6;
    assert(g3GeometryCoverage(&d,vp,false)==G3RayColor);
    vp[2]=360;
    assert(!g3GeometryCoverage(&d,vp,false));
    vp[2]=-360;
    c[0x205]=0;
    c[0x1e0]=1u<<30;
    assert(!g3GeometryCoverage(&d,vp,false));
    c[0x1e0]=0;
    c[0x8e]=7;
    assert(!g3GeometryCoverage(&d,vp,false));
    c[0x8e]=15;
    d.vs=0x475a41468b1a1fbc;
    d.ps=0x475a4146e3a74097;
    assert(!g3GeometryCoverage(&d,vp,true));
    c[0x8e]=c[0x8f]=255;
    assert(g3GeometryCoverage(&d,vp,true)==G3CompositeColor);
    c[0x1e1]=1u<<30;
    assert(!g3GeometryCoverage(&d,vp,true));
    c[0x1e1]=0;
    c[0x81]|=1;
    assert(!g3GeometryCoverage(&d,vp,true));
    g3ResetDrawScissors(c);
    vp[2]=359;
    assert(!g3GeometryCoverage(&d,vp,true));
    float v[]={-1,3,0,0,0, 3,-1,1,0,0, -1,-1,1,0,0};
    assert(g3PostPositions(v,20,true,true));
    assert(!g3PostPositions(v,8,true,true));
    v[7]=NAN;
    assert(!g3PostPositions(v,20,true,true));
    v[7]=0;
    const float reversed[]={-1,3,-1,-1,3,-1};
    assert(g3PostPositions(reversed,8,false,false));
    assert(!g3PostPositions(reversed,8,false,true));
    v[1]=1;
    assert(!g3PostPositions(v,20,true,true));
}
