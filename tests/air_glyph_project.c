#include "../packaging/ios/AirGlyphProject.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    uint32_t words[45]={0};
    float matrices[32]={0};
    for(unsigned i=0;i<4;++i) matrices[5*i]=matrices[16+5*i]=1;
    const float xy[6][2]={{-.5f,.5f},{.5f,.5f},{.5f,-.5f},{-.5f,.5f},{.5f,-.5f},{-.5f,-.5f}};
    float vp[4]={0,0,1280,720},clip[4]={1,1,1,0},box[4];
    memcpy(words,matrices,sizeof(matrices));
    assert(airGlyphProject(words,xy,vp,clip,box));
    assert(box[0]==320 && box[1]==180 && box[2]==960 && box[3]==540);
    matrices[12]=.5f;
    memcpy(words,matrices,sizeof(matrices));
    assert(airGlyphProject(words,xy,vp,clip,box));
    assert(box[0]==640 && box[2]==1280);
    words[36]=1;
    assert(!airGlyphProject(words,xy,vp,clip,box));
    words[36]=0;words[44]=3;
    float offset=5;
    memcpy(words+40,&offset,sizeof(offset));
    assert(airGlyphProject(words,xy,vp,clip,box));
    assert(box[0]==960 && box[1]==360 && box[2]==1600 && box[3]==720);
    offset=NAN;memcpy(words+40,&offset,sizeof(offset));
    assert(!airGlyphProject(words,xy,vp,clip,box));
    words[44]=0; matrices[31]=0;
    memcpy(words,matrices,sizeof(matrices));
    assert(!airGlyphProject(words,xy,vp,clip,box));
    matrices[31]=1;matrices[0]=NAN;
    memcpy(words,matrices,sizeof(matrices));
    assert(!airGlyphProject(words,xy,vp,clip,box));
    puts("Air glyph CPU projection: 3 positive and 4 negative cases");
}
