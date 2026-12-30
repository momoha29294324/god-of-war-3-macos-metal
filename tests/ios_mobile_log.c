// SPDX-License-Identifier: GPL-2.0-or-later
#include "MobileLog.h"
#include "Bootstrap.h"
#include "MobileGameAlert.h"
#include "RenderDiagnostic.h"
#include <assert.h>
#include <stdio.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <unistd.h>

static void *workerFault(void *unused) {
    (void)unused;
    __builtin_trap();
}

int main(int argc,char **argv) {
    assert(argc==3 && g3_mobile_log_start(argv[1]));
    assert(g3_mobile_log_install_signals());
    g3_mobile_log_uncaught_objc();
    char report[512], tiny[2];
    g3_render_shader_reset();
    g3_render_shader_failure(false,42,"missing-program",NULL);
    g3_render_shader_failure(false,99,"missing-layout","attribute-unmapped");
    g3_render_shader_failure(true,255,"private/path","private/user");
    g3_render_shader_report(report,sizeof(report));
    assert(!strcmp(report,"\nvertex: 000000000000002a (missing-program)\nfragment: 00000000000000ff (unclassified)"));
    g3_render_shader_report(tiny,sizeof(tiny)); assert(tiny[1]==0);
    assert(!strcmp(g3_mobile_known_stop("/private/rom"),"unclassified"));
    g3_render_shader_reset(); g3_render_shader_report(report,sizeof(report)); assert(!report[0]);
    char bindReport[512];
    g3_render_shader_failure(true,0x3ea8243dc299f63dULL,"layout-rejected",NULL);
    g3_render_indexed_resource_failure(true,0x3ea8243d8634f5c0ULL,0x3ea8243dc299f63dULL,0,404,1,4,3,2);
    g3_render_indexed_resource_failure(false,2,3,0,500,2,9,-1,-1);
    g3_render_shader_report(bindReport,sizeof(bindReport));
    assert(!strcmp(bindReport,"\nfragment: 3ea8243dc299f63d (layout-rejected)"
           "\nindexed-bind: variant=0 op=texture-type binding=4 expected=3 actual=2 location=Geometry.inc:404"
           "\nstage=fragment vs=3ea8243d8634f5c0 ps=3ea8243dc299f63d"));
    if (!strcmp(argv[2],"indexed-alert")) {
        assert(g3_mobile_log_capture_stdio());
        // Same API as App.m::reportGameStop: no UI or copy action needed.
        assert(!setenv("G3_METAL_STATS","0",1));
        g3_mobile_log_guest_stop("Metal 4 indexed triangles");
        G3MobileGameAlert alert=g3_mobile_log_game_alert("Metal 4 indexed triangles",
                                                       "/private/game/save",false,0);
        assert(!strcmp(alert.reason,"Metal 4 indexed triangles"));
        assert(!strcmp(alert.shader,bindReport));
        // The parent verifies the persisted entry before this process exits.
        for (;;) pause();
    }
    if (!strcmp(argv[2],"indexed-depth-alert")) {
        assert(g3_mobile_log_capture_stdio());
        assert(!setenv("G3_METAL_STATS","0",1));
        g3_render_shader_reset();
        G3DepthAttachmentInfo info={{960,540,2,260},{960,540,1,80},960,540,G3DepthOwnerValid,{960,540,1,260},G3DepthBasesDifferent,1,true,false};
        g3_render_depth_begin_job(3123);
        g3_render_depth_attachment_failure(G3DepthAttachmentSampleCount,0x16e114da5547ec23ULL,
                                          0x16e114da9da4908fULL,828,&info);
        const G3GnmStop packet={.site=G3_GNM_PACKET,.packetWord=150420,.opcode=0x27,.hasPacket=true};
        const uint64_t receipt=g3_render_depth_commit_stop("Metal 4 indexed triangles",3123,&packet);
        assert(receipt);
        G3MobileGameAlert alert=g3_mobile_log_game_alert("Metal 4 scanout copy failed",NULL,false,receipt);
        assert(!alert.shader[0]); // Even an otherwise valid indexed token cannot appear here.
        alert=g3_mobile_log_game_alert("Metal 4 indexed triangles","/private/rom",false,receipt);
        assert(!strcmp(alert.reason,"Metal 4 indexed triangles"));
        assert(strstr(alert.shader,"indexed-depth: reason=color-depth-samples"));
        assert(strstr(alert.shader,"vs=16e114da5547ec23 ps=16e114da9da4908f"));
        for (;;) pause();
    }
    if (!strcmp(argv[2],"unknown-alert")) {
        g3_render_shader_reset();
        g3_render_shader_failure(false,42,"layout-rejected","reflection-layout-rejected");
        g3_render_shader_failure(true,255,"private/path","private/user");
        G3MobileGameAlert alert=g3_mobile_log_game_alert("/private/missing","Metal 4 fullscreen pass",true,0);
        assert(!strcmp(alert.reason,"Metal 4 fullscreen pass"));
        assert(strstr(alert.shader,"reflection-layout-rejected"));
        g3_render_shader_reset();
        g3_render_dual_failure(G3DualOwner,1564,720,1664,1,G3DepthOwnerInvalidated);
        g3_render_dual_failure(G3DualUpload,1,2,3,4,G3DepthOwnerValid);
        alert=g3_mobile_log_game_alert("Metal 4 dual color pass",NULL,false,0);
        assert(!strcmp(alert.shader,"\ndual-color: stage=source-owner draw=1564x720 pitch=1664 sourceSamples=1 owner=invalidated"));
        alert=g3_mobile_log_game_alert("/private/missing","/private/secret",false,0);
        assert(!strcmp(alert.reason,"unclassified") && !alert.shader[0]);
        g3_render_shader_reset();
        g3_render_dual_report(report,sizeof(report)); assert(!report[0]);
        const G3GnmStop packet={.site=G3_GNM_PACKET,.packetWord=103391,.opcode=0x27,.hasPacket=true};
        g3_render_depth_begin_job(2140);
        G3ColorStatus status={G3DepthOwnerInvalidated,G3ColorWriteback};
        g3_render_color_attachment_failure(false,status,1,2,1051,1564,720,1);
        g3_render_color_attachment_failure(true,status,3,4,1071,1564,720,1);
        uint64_t token=g3_render_depth_commit_stop("Metal 4 indexed triangles",2140,&packet);
        assert(token);
        g3_render_stop_report(report,sizeof(report),0); assert(!report[0]);
        alert=g3_mobile_log_game_alert("Metal 4 indexed triangles",NULL,false,token);
        assert(strstr(alert.shader,"indexed-color: target=primary owner=invalidated cause=writeback"));
        assert(!strstr(alert.shader,"indexed-depth"));
        assert(strstr(alert.shader,"job=2140 packetWord=103391 opcode=0x27"));
        g3_render_shader_reset();
        g3_render_stop_report(report,sizeof(report),token); assert(!report[0]);

        const G3GnmStop indexed={.site=G3_GNM_PACKET,.packetWord=214295,.opcode=0x27,.hasPacket=true};
        G3Draw draw={.vs=0x8cc3878b10b611adULL,.ps=0x8cc3878b48737082ULL,.index_count=1200,
                     .width=1564,.height=720,.color_samples=2};
        G3SurfaceFailure failure={.stage=G3IxSurfaceOwner,.status=status,.count=42,.hostSamples=1,
                                  .width=1564,.height=720,.textureWidth=1172,.textureHeight=540,.samples=1};
        g3_render_depth_begin_job(97842);
        g3_render_indexed_failure(&draw,G3IxTargetAddress,G3IxBootstrap,650,NULL);
        assert(!g3_render_depth_commit_stop("Metal 4 indexed triangles",97842,&indexed)); // not geometry
        draw.context=draw.flat;
        g3_render_indexed_failure(&draw,failure.stage,G3IxGeometry,1053,&failure);
        g3_render_indexed_scene(1172,540,1);
        g3_render_indexed_failure(&draw,G3IxDrawCallback,G3IxBootstrap,670,NULL);
        assert(!g3_render_depth_commit_stop("Metal 4 indexed triangles",97841,&indexed));
        token=g3_render_depth_commit_stop("Metal 4 indexed triangles",97842,&indexed);
        assert(token);
        alert=g3_mobile_log_game_alert("Metal 4 indexed triangles",NULL,false,token);
        assert(strstr(alert.shader,"indexed: stage=surface-owner location=Geometry.inc:1053"));
        assert(strstr(alert.shader,"guestDraw=1564x720 guestSamples=2"));
        assert(strstr(alert.shader,"scene=1172x540 msaa=1x"));
        assert(strstr(alert.shader,"metalTexture=1172x540/1x owner=invalidated cause=writeback"));
        assert(!strstr(alert.shader,"draw-callback"));
        g3_render_shader_reset();
        g3_render_stop_report(report,sizeof(report),token); assert(!report[0]);
        g3_render_depth_begin_job(97843);
        assert(!g3_render_depth_commit_stop("Metal 4 indexed triangles",97843,&indexed));
        g3_render_indexed_failure(&draw,G3IxReplayBegin,G3IxScreen,2359,NULL);
        token=g3_render_depth_commit_stop("Metal 4 indexed triangles",97843,&indexed);
        assert(token);
        alert=g3_mobile_log_game_alert("Metal 4 indexed triangles",NULL,false,token);
        assert(strstr(alert.shader,"indexed: stage=replay-begin location=Screen.m:2359"));
        assert(!strstr(alert.shader,"surfaces=") && !strstr(alert.shader,"scene="));
        return 0;
    }
    g3_render_shader_reset();
    g3_render_shader_report(bindReport,sizeof(bindReport)); assert(!bindReport[0]);
    if (!strcmp(argv[2],"startup")) {
        assert(g3_mobile_log_capture_stdio() && g3_mobile_log_capture_stdio());
        g3_mobile_log("launch fixture");
        printf("iOS VideoOut: %u render targets %ux%u, pitch %u, format %#x, tiling %u\n",3,1280,720,1280,0x80000000u,2);
        fprintf(stderr,"GNM: unsupported opcode %#x at %u\n",0x50,16);
        printf("STOP: first unsupported PS4 import: /private/import (index 72)\n");
        printf("Starting linked module 2 at image offset 0x12345; native bindings=17\n");
        printf("Runtime: open(/private/name/saves) -> not found\n");
        fprintf(stderr,"token=not-for-log https://secret.example\n");
        write(STDERR_FILENO,"system-crash-channel\n",21);
        for (int i=0;i<5000;i++) {
            fprintf(stderr,"GNM submit %d dcb=23 bytes=90000\n",i);
            fprintf(stderr,"GNM invalid command array count=%u\n",77u);
        }
        // Overflow cannot make a fake diagnostic or suffix survive.
        fputs("GNM worker stopped: GNM WAIT_REG_MEM",stderr);
        for (int i=0;i<1200;i++) fputc('x',stderr);
        fputc('\n',stderr);
        fprintf(stderr,"GNM worker stopped: /private/game/secret\n");
        g3_mobile_log_guest_stop("GNM WAIT_REG_MEM");
        g3_mobile_log("boot complete");
        return 0;
    }
    if (!strcmp(argv[2],"blocked")) {
        assert(g3_mobile_log_capture_stdio());
        fputs("GNM worker stopped: GNM WAIT_REG_MEM\n",stderr);
        g3_mobile_log("gpu-drain waiting");
        // Parent reads both lines from the live process then terminates it.
        for (;;) pause();
    }
    if (!strcmp(argv[2],"worker-fault")) {
        g3_mobile_log("launch fixture version=1.2.3 build=42 revision=abcdef0");
        for (int i=0;i<6000;i++) g3_mobile_log("sample-before-worker-fault %d",i);
        pthread_t worker;
        assert(!pthread_create(&worker,NULL,workerFault,NULL));
        pthread_join(worker,NULL);
        return 1;
    }
    assert(!strcmp(argv[2],"fatal"));
    struct rlimit no_core={0,0};
    assert(!setrlimit(RLIMIT_CORE,&no_core));
    assert(g3_mobile_log_capture_stdio());
    fprintf(stderr,"STOP: guest raised debug exception code=0x5 argument=0xeebbee\n");
    fputs("GNM worker stopped: GNM SET_PREDICATION",stderr);
    g3_mobile_log_flush();
    g3_mobile_log("host-fatal fixture");
    abort();
}
