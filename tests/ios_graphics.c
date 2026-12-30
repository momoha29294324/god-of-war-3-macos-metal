// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>
#include <stdio.h>
#define GOW3_HOST_COMPONENT_TEST
#include "packaging/ios/Events.c"
#include "packaging/ios/Texture.h"

int gow3_ios_video_active(void) { return 1; }
uint64_t runtime_read_tsc(void) { return 17; }
uintptr_t runtime_lookup(const RuntimeExport *table,size_t count,const char *nid) {
    (void)table; (void)count; (void)nid; return 0;
}

static void check_events(void) {
    int64_t q, second;
    assert(!create_queue(&q,"video") && !create_queue(&second,"isolated"));
    assert(!add_flip(q,1,(void *)7));
    assert(!add_graphics(q,0x40,(void *)8));
    assert(!add_edge(q,6));
    assert(!add_user(second,6));
    uint32_t us=0;
    Event e;
    int n;
    assert(wait_events(q,&e,1,&n,&us)==ERROR(ETIMEDOUT) && !n);
    assert(!trigger_user(q,6,(void *)9));
    assert(!wait_events(q,&e,1,&n,&us) && n==1);
    assert(e.id==6 && e.filter==USER_EVENT && e.user==(void *)9 && !e.data && e.flags==0x21);
    assert(wait_events(q,&e,1,&n,&us)==ERROR(ETIMEDOUT));
    assert(!trigger_user(second,6,(void *)123));
    for (int i=0;i<2;i++) {
        assert(!wait_events(second,&e,1,&n,&us));
        assert(e.id==6 && e.user==(void *)123 && e.flags==1);
    }
    assert(!delete_user(second,6));
    assert(trigger_user(second,6,NULL)==ERROR(ENOENT));
    gow3_ios_eop();
    assert(!wait_events(q,&e,1,&n,&us));
    assert(e.id==0x40 && e.filter==GRAPHICS && e.user==(void *)8);
    assert(!remove_graphics(q,0x40));
    gow3_ios_eop();
    assert(wait_events(q,&e,1,&n,&us)==ERROR(ETIMEDOUT));
    uint32_t before=g3FlipProgress();
    gow3_ios_flip_event(-45);
    assert(!wait_events(q,&e,1,&n,&us));
    int64_t arg=0;
    assert(e.filter==VIDEO && !event_id(&e) && event_count(&e)==1 && e.user==(void *)7);
    assert(!event_data(&e,&arg) && arg==-45);
    assert(g3FlipProgress()==before);
    assert(wait_events(q,&e,1,&n,&us)==ERROR(ETIMEDOUT));
    assert(g3FlipProgress()==before+1 && g3WaitForFlipProgress(before));
    assert(g3WaitForFlipProgress(before+1)); // bounded timeout, no event
    assert(wait_events(q,&e,1,&n,&us)==ERROR(ETIMEDOUT) && g3FlipProgress()==before+1);
    assert(!delete_queue(q) && !delete_queue(second));
    assert(wait_events(q,&e,1,&n,&us)==ERROR(EBADF));
}

static void check_textures(void) {
    uint8_t tile[1024]={0}, pixels[35*5*4+1]={0};
    const unsigned w=35,h=5;
    assert(g3_bc_size(64,h)==sizeof(tile));
    tile[0]=255;
    tile[8]=80;
    tile[16]=40;
    tile[512]=123;
    tile[24+2]=7;
    pixels[w*h]=71;
    g3_bc4_decode(pixels,tile,w,h,64);
    assert(pixels[0]==255 && pixels[4]==80 && pixels[4*w]==40 && pixels[32]==123);
    assert(pixels[4*w+4]==255 && pixels[w*h]==71);
    memset(tile,0,sizeof(tile));
    tile[1]=0xf8; tile[2]=31; tile[4]=0xe4;
    pixels[w*h*4]=39;
    g3_bc1_decode(pixels,tile,w,h,64);
    assert(pixels[0]==255 && pixels[1]==0 && pixels[2]==0 && pixels[3]==255);
    assert(pixels[4]==0 && pixels[6]==255 && pixels[8]==170 && pixels[10]==85);
    assert(pixels[12]==85 && pixels[14]==170 && pixels[w*h*4]==39);
}

int main(void) {
    check_events();
    check_textures();
    puts("Darwin user, flip and EOP events, BC1 and BC4 fixtures OK");
}
