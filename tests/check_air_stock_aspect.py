# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the shared iOS and Mac Play geometry without launching the game."""
from pathlib import Path
import subprocess
import tempfile

ios = Path(__file__).resolve().parents[1] / "packaging/ios"
source = r"""
#include <assert.h>
#define G3_PLAY_ASPECT 1
#include "SceneSize.h"
#include "PlayOverlay.h"
#include "AirNativeDualPadded.h"
G3PlayExtent g3PlayBoundExtent(void) { return (G3PlayExtent){1560,720}; }

static void check(unsigned base, double w, double h, unsigned width, unsigned height, unsigned pitch) {
    G3PlayExtent landscape=g3PlayExtent(base,w,h);
    G3PlayExtent portrait=g3PlayExtent(base,h,w);
    assert(landscape.width==width && landscape.height==height);
    assert(portrait.width==width && portrait.height==height);
    assert(g3PlayBaseHeight(width,height)==(base==720 ? 720 : 0));
    assert(g3PlayPitch(width)==pitch);
    assert(g3PlayOutputHeight(width,w,h)==height);
}

static void checkOverlays(void) {
    const uint64_t movieVS=UINT64_C(0x389ff359a6600ae9), moviePS=UINT64_C(0x389ff35920ae10eb);
    const G3PlayExtent phone=g3PlayExtent(720,2736,1260);
    float quad[4][5]={{384,-9},{416,9},{416,-9},{384,9}};
    float vp[]={782,782,-360,360,0.5f,0.5f};
    assert(!g3PlayApplyOverlay(movieVS,0,phone,phone,quad,vp));
    quad[3][0]=390;
    assert(!g3PlayApplyOverlay(movieVS,moviePS,phone,phone,quad,vp));
    quad[3][0]=384;
    vp[1]=700;
    assert(!g3PlayApplyOverlay(movieVS,moviePS,phone,phone,quad,vp));
    vp[1]=782;
    const float original[]={782,782,-360,360,0.5f,0.5f};
    assert(g3PlayApplyOverlay(movieVS,moviePS,phone,phone,quad,vp)==G3OverlayMovie);
    assert(!memcmp(original,vp,sizeof(vp)));

    float stock[]={640,640,-360,360,1,0};
    assert(!g3PlayApplyOverlay(movieVS,moviePS,(G3PlayExtent){1280,720},(G3PlayExtent){1280,720},quad,stock));
    assert(stock[0]==640 && stock[2]==-360);
    // A 16:9 allocation can present a tall movie or a wide menu without
    // changing its logical viewport, center or scissor.
    const G3PlayExtent storage={1280,720},tall={1280,960};
    assert(g3PlayApplyOverlay(movieVS,moviePS,storage,tall,quad,stock)==G3OverlayMovie);
    assert(stock[0]==640 && stock[2]==-270 && stock[3]==360);
    stock[2]=-360;
    assert(g3PlayApplyOverlay(0x4aec30af299c282c,0x4aec30af92955845,storage,phone,quad,stock)==G3OverlayCover);
    assert(stock[0]==782 && stock[1]==640 && stock[3]==360);
    float tablet[]={640,640,-480,480,1,0};
    assert(g3PlayApplyOverlay(movieVS,moviePS,(G3PlayExtent){1280,960},(G3PlayExtent){1280,960},quad,tablet)==G3OverlayMovie);
    assert(tablet[0]==640 && tablet[1]==640 && tablet[2]==-360 && tablet[3]==480);
    assert(tablet[3]+tablet[2]==120 && tablet[3]-tablet[2]==840);
    tablet[2]=-480;
    assert(g3PlayApplyOverlay(0x042f13b5d3f8b18c,0x042f13b53cf97b6a,
                              (G3PlayExtent){1280,960},(G3PlayExtent){1280,960},quad,tablet)==G3OverlayCover);
    assert(fabsf(tablet[0]-640*4.f/3)<0.001f && tablet[2]==-640);
    float wide[]={840,840,-360,360,1,0};
    assert(g3PlayApplyOverlay(0x4aec30af299c282c,0x4aec30af92955845,
                              (G3PlayExtent){1680,720},(G3PlayExtent){1680,720},quad,wide)==G3OverlayCover);
    assert(wide[0]==840*21.f/16 && wide[2]==-360*21.f/16);
    float reveal[4][5]={{-8.6245f,-4.8513f},{8.6245f,4.8513f},
                        {8.6245f,-4.8513f},{-8.6245f,4.8513f}};
    float title[]={782,782,-360,360,1,0};
    assert(!g3PlayApplyOverlay(0x076e84f91d7d292e,0x076e84f998e69113,phone,phone,quad,title));
    assert(g3PlayApplyOverlay(0x076e84f91d7d292e,0x076e84f998e69113,phone,phone,reveal,title)==G3OverlayCover);
    assert(fabsf(title[0]-782*1564.f/1280)<0.001f && fabsf(title[2]+360*1564.f/1280)<0.001f);
    assert(title[1]==782 && title[3]==360 && title[4]==1 && title[5]==0);
    assert(!g3PlayApplyOverlay(0x076e84f91d7d292e,0x076e84f998e69113,phone,phone,reveal,title));
}
int main(void) {
    checkOverlays();
    const size_t bytes=g3PlayPaddedSource(1560,720,1664);
    assert(bytes==1664*768*8);
    uint32_t c[0x330]={[0x319]=0xcf000cf,[0x328]=0xcf000cf,[0x31a]=0x4dff,
        [0x329]=0x4dff,[0x31d]=0x1ca,[0x32c]=0x1ce};
    assert(g3PlayDualAttachments(c,1664,bytes));
    c[0x319]=0xcf00cf;
    assert(!g3PlayDualAttachments(c,1664,bytes));
    check(720,4,3,1280,960,1280);
    check(720,16,10,1280,800,1280);
    check(720,16,9,1280,720,1280);
    check(720,19.5,9,1560,720,1664);
    check(720,21,9,1680,720,1792);
    check(540,4,3,960,720,1024);
    check(540,16,9,960,540,1024);
    check(540,21,9,1260,540,1280);
    assert(g3PlayFocalScale(1560,720)==1.21875f);
    assert(g3PlayFocalScale(1280,960)==1.0f);
    assert(g3PlayExtent(720,32,9).width==1680);
    assert(g3PlayExtent(720,1,1).height==960);
    assert(!g3PlayExtent(720,0,9).width && g3PlayExtent(900,16,9).width==1600);
    G3PlayExtent guest={1280,720}, scene={1099,637}, shadow={2048,2048};
    assert(g3SameSize(g3SceneTarget(guest,scene,guest),scene));
    assert(g3SameSize(g3SceneTarget(guest,scene,shadow),shadow));
    assert(g3SameSize(g3SceneTarget(guest,scene,(G3PlayExtent){640,360}),(G3PlayExtent){550,319}));
    assert(g3SameSize(g3UnpackScene(g3PackScene(scene)),scene));
    assert(g3SceneEdge(1280,1280,1099)==1099 && g3SceneEdge(640,1280,1099)==550);
    assert(g3ValidScene(scene) && !g3ValidScene((G3PlayExtent){0,1}));
    assert(g3ScenePixels("16384")==16384 && !g3ScenePixels("16385") && !g3ScenePixels("-1"));
    float strip[]={-1,-1,0,0,720, 1,1,0,1280,0};
    g3ScalePixelUV(strip,2,guest,scene);
    assert(strip[0]==-1 && strip[4]==637 && strip[5]==1 && strip[8]==1099);
    float triangle[]={-1,3,0,0,-720, 3,-1,0,2560,720, -1,-1,0,0,720};
    assert(g3PixelTriangle(triangle+3,20,guest));
    assert(!g3PixelTriangle(triangle+3,20,scene));
    g3ScalePixelUV(triangle,3,guest,scene);
    assert(g3PixelTriangle(triangle+3,20,scene));
    assert(triangle[4]==-637 && triangle[8]==2198 && triangle[14]==637);
    G3PlayExtent parsed;
    assert(g3ParseScene("1099x637",&parsed) && g3SameSize(scene,parsed));
    assert(!g3ParseScene("1x4294967297",&parsed) && !g3ParseScene("1x-1",&parsed));
    assert(!g3ParseScene("1x2x3",&parsed) && !g3ParseScene("0x720",&parsed));
    assert(!g3PlayBaseHeight(1280,540) && !g3PlayBaseHeight(1282,720));
}
"""
with tempfile.TemporaryDirectory() as directory:
    binary = Path(directory) / "aspect"
    subprocess.run(["xcrun", "clang", "-arch", "arm64", "-I", str(ios), "-x", "c",
                    "-", "-o", str(binary)], input=source, text=True, check=True)
    subprocess.run([binary], check=True)
