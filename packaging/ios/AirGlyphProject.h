// Narrow CPU witness for the audited, unskinned eb509171 VS variant zero.
// Never used to alter a GPU binding or claim fragments survived depth.
#ifndef AIR_GLYPH_PROJECT_H
#define AIR_GLYPH_PROJECT_H
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
static inline bool airGlyphProject(const uint32_t *words,const float xy[6][2],
                                    const float vp[4],const float clip[4],float box[4]) {
    if(words[36]!=0 || !(vp[2]>0) || !(vp[3]>0)) return false;
    float offset=0;
    if (words[44]==3) {
        memcpy(&offset,words+40,sizeof(offset));
        if (!isfinite(offset)) return false;
    }
    float m[32]; memcpy(m,words,sizeof(m));
    for(unsigned i=0;i<32;++i) if(!isfinite(m[i])) return false;
    box[0]=box[1]=INFINITY;box[2]=box[3]=-INFINITY;
    for(unsigned i=0;i<6;++i) {
        const float x=words[44]==3 ? fmaf(offset,0.100000001490116119384765625f,xy[i][0]) : xy[i][0];
        const float y=words[44]==3 ? fmaf(offset,-0.100000001490116119384765625f,xy[i][1]) : xy[i][1];
        float v[3];
        for(unsigned k=0;k<3;++k)
            v[k]=fmaf(m[k],x,fmaf(m[4+k],y,m[12+k]));
        float q[4];
        for(unsigned k=0;k<4;++k)
            q[k]=fmaf(m[16+k],v[0],fmaf(m[20+k],v[1],fmaf(m[24+k],v[2],m[28+k])));
        if(!isfinite(q[3]) || q[3]<=0) return false;
        float p[2]={vp[0]+(1+clip[0]*q[0]/q[3])*vp[2]*.5f,
                    vp[1]+(1-clip[1]*q[1]/q[3])*vp[3]*.5f};
        if(!isfinite(p[0]) || !isfinite(p[1])) return false;
        for(unsigned k=0;k<2;++k) {box[k]=fminf(box[k],p[k]);box[2+k]=fmaxf(box[2+k],p[k]);}
    }
    return true;
}
#endif
