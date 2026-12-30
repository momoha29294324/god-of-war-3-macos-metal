// SPDX-License-Identifier: GPL-2.0-or-later
#include "RenderDiagnostic.h"
#include <assert.h>
#include <pthread.h>

static void *later(void *unused) {
    (void)unused;
    g3_render_shader_failure(false,99,"missing-layout","descriptor-unmapped");
    g3_render_indexed_resource_failure(false,99,100,0,1,2,2,-1,-1);
    return NULL;
}

int main(void) {
    for (unsigned i=1;i<G3IxCount;i++) {
        const char *name=g3_indexed_stage_name((G3IndexedStage)i);
        assert(*name && strcmp(name,"unclassified"));
        for (unsigned j=1;j<i;j++)
            assert(strcmp(name,g3_indexed_stage_name((G3IndexedStage)j)));
    }
    assert(!g3_render_readback_enabled(NULL));
    assert(!g3_render_readback_enabled("0"));
    assert(!g3_render_readback_enabled("true"));
    assert(g3_render_readback_enabled("1"));
    char report[512], tiny[1];
    g3_render_shader_reset();
    g3_render_shader_failure(false,42,"layout-rejected","vertex-input-incompatible");
    g3_render_shader_failure(true,0x3ea8243dc299f63dULL,"layout-rejected","reflection-layout-rejected");
    g3_render_compute_failure(3,true);
    g3_render_indexed_resource_failure(true,42,0x3ea8243dc299f63dULL,2,404,1,4,3,2);
    pthread_t other;
    assert(!pthread_create(&other,NULL,later,NULL));
    assert(!pthread_join(other,NULL));
    g3_render_shader_report(report,sizeof(report));
    assert(strstr(report,"vertex: 000000000000002a (layout-rejected; vertex-input-incompatible)"));
    assert(strstr(report,"fragment: 3ea8243dc299f63d (layout-rejected; reflection-layout-rejected)"));
    assert(strstr(report,"compute: 0000000000000003 (wrong-stage)"));
    assert(strstr(report,"variant=2 op=texture-type binding=4 expected=3 actual=2 location=Geometry.inc:404"));
    g3_render_shader_report(tiny,sizeof(tiny));
    assert(!tiny[0]);
    g3_render_shader_reset();
    g3_render_compute_rejection(4,G3ComputeIncompatible);
    g3_render_compute_rejection(4,G3ComputeDispatch);
    g3_render_shader_report(report,sizeof(report));
    assert(strstr(report,"compute: 0000000000000004 (incompatible-specialization)"));
    assert(!strstr(report,"missing-program"));
    g3_render_shader_reset();
    g3_render_indexed_resource_failure(false,7,8,0x201,429,3,0,-1,-1);
    g3_render_shader_report(report,sizeof(report));
    assert(strstr(report,"op=pipeline-create") && strstr(report,"vertex_variant=1 fragment_variant=2"));
    g3_render_shader_reset();
    g3_render_shader_failure(false,42,"translation-failed",NULL);
    g3_render_shader_failure(true,43,"metal-compile-failed",NULL);
    g3_render_shader_failure(false,42,"missing-program",NULL);
    g3_render_shader_report(report,sizeof(report));
    assert(strstr(report,"vertex: 000000000000002a (translation-failed)"));
    assert(strstr(report,"fragment: 000000000000002b (metal-compile-failed)"));
    assert(!strstr(report,"missing-program"));
    g3_render_shader_reset();
    assert(g3_depth_attachment_check(false,false,false,true,true,true)==G3DepthAttachmentMissing);
    assert(g3_depth_attachment_check(true,false,false,true,true,true)==G3DepthAttachmentFormat);
    assert(g3_depth_attachment_check(true,true,false,true,true,true)==G3DepthAttachmentStale);
    assert(g3_depth_attachment_check(true,true,true,true,true,true)==G3DepthAttachmentTooSmall);
    assert(g3_depth_attachment_check(true,true,true,false,true,true)==G3DepthAttachmentColorExtent);
    assert(g3_depth_attachment_check(true,true,true,false,false,true)==G3DepthAttachmentSampleCount);
    assert(g3_depth_attachment_check(true,true,true,false,false,false)==G3DepthAttachmentOK);
    G3DepthAttachmentInfo mismatch={{960,540,2,260},{960,540,1,80},960,540,G3DepthOwnerValid,{960,540,1,260},G3DepthBasesDifferent,1,true,false};
    G3GnmStop packet={.site=G3_GNM_PACKET,.hasPacket=true,.opcode=0x27,.packetWord=150420};
    g3_render_depth_begin_job(3123);
    g3_render_depth_attachment_failure(G3DepthAttachmentSampleCount,0x16e114da5547ec23ULL,
                                      0x16e114da9da4908fULL,828,&mismatch);
    g3_render_depth_attachment_failure(G3DepthAttachmentMissing,1,2,829,&mismatch);
    g3_render_shader_report(report,sizeof(report)); assert(!report[0]);
    assert(!g3_render_depth_commit_stop("Metal 4 scanout copy failed",3123,&packet));
    assert(!g3_render_depth_commit_stop("Metal 4 indexed triangles",3124,&packet));
    G3GnmStop notPacket={.site=G3_GNM_SUBMIT};
    assert(!g3_render_depth_commit_stop("Metal 4 indexed triangles",3123,&notPacket));
    uint64_t receipt=g3_render_depth_commit_stop("Metal 4 indexed triangles",3123,&packet);
    assert(receipt);
    g3_render_stop_report(report,sizeof(report),receipt+1); assert(!report[0]);
    g3_render_stop_report(report,sizeof(report),receipt);
    assert(strstr(report,"indexed-depth: reason=color-depth-samples guestDraw=960x540"));
    assert(strstr(report,"depth=960x540/2x format=260 color=960x540/1x format=80 owner=valid"));
    assert(strstr(report,"vs=16e114da5547ec23 ps=16e114da9da4908f location=Geometry.inc:828"));
    assert(!strstr(report,"missing-depth"));
    g3_render_shader_report(tiny,sizeof(tiny)); assert(!tiny[0]);
    g3_render_shader_reset();
    g3_render_shader_report(report,sizeof(report)); assert(!report[0]);
    assert(!strcmp(g3_depth_owner_reason(G3DepthOwnerUnregistered),"unregistered"));
    assert(!strcmp(g3_depth_owner_reason(G3DepthOwnerInvalidated),"invalidated"));
    assert(!strcmp(g3_depth_owner_reason(G3DepthOwnerPendingWrite),"write-pending"));
    assert(!strcmp(g3_depth_owner_reason(G3DepthOwnerMappingUnstable),"mapping-unavailable"));
    assert(!strcmp(g3_depth_owner_reason(G3DepthOwnerRemapped),"remapped"));
    // Reset invalidates both a prior winning UI receipt and an old worker's
    // pending ordinal, even if a fresh boot later starts at the same job.
    g3_render_stop_report(report,sizeof(report),receipt); assert(!report[0]);
    g3_render_depth_begin_job(3123);
    g3_render_depth_attachment_failure(G3DepthAttachmentSampleCount,1,2,801,&mismatch);
    g3_render_shader_reset();
    assert(!g3_render_depth_commit_stop("Metal 4 indexed triangles",3123,&packet));
    g3_render_depth_begin_job(3123);
    mismatch.owner=G3DepthOwnerPendingWrite;
    g3_render_depth_attachment_failure(G3DepthAttachmentStale,1,2,801,&mismatch);
    uint64_t laterReceipt=g3_render_depth_commit_stop("Metal 4 indexed triangles",3123,&packet);
    assert(laterReceipt && receipt!=laterReceipt);
    g3_render_stop_report(report,sizeof(report),receipt); assert(!report[0]);
    g3_render_stop_report(report,sizeof(report),laterReceipt);
    assert(strstr(report,"reason=depth-registration-invalid"));
    assert(strstr(report,"owner=write-pending"));
    assert(g3_depth_base_relation(0,0)==G3DepthBasesMissing);
    assert(g3_depth_base_relation(0,1)==G3DepthBaseReadMissing);
    assert(g3_depth_base_relation(1,0)==G3DepthBaseWriteMissing);
    assert(g3_depth_base_relation(0x70c05480,0x70c05480)==G3DepthBasesSame);
    assert(g3_depth_base_relation(0x70c03480,0x70c05480)==G3DepthBasesDifferent);
    assert(strstr(report,"z-bases=different z=read-only guest-depth=1x read-object=960x540/1x format=260"));
    assert(!strstr(report,"70c05480") && !strstr(report,"70c03480"));
    // Exact observed fault control, with synthetic split bases. Verify
    // independent Z_INFO samples; do not infer actual split from the log.
    uint32_t context[0x201]={0};
    context[0x10]=3;
    context[0x12]=0x70c03480;
    context[0x14]=0x70c05480;
    context[0x200]=0x700732;
    G3LiverpoolDepthReceipt r=g3_liverpool_depth_receipt(context);
    assert(r.bases==G3DepthBasesDifferent && r.testsDepth && !r.writesDepth && r.guestSamples==1);
    // The same packet can have a two-sample depth descriptor while the
    // color attachment is one-sample; the attachment guard still rejects.
    context[0x10]|=4;
    r=g3_liverpool_depth_receipt(context);
    assert(r.guestSamples==2 && !r.writesDepth && r.bases==G3DepthBasesDifferent);
    assert(g3_depth_attachment_check(true,true,true,false,false,true)==G3DepthAttachmentSampleCount);
    context[0x200]|=4;
    r=g3_liverpool_depth_receipt(context);
    assert(r.writesDepth && r.bases==G3DepthBasesDifferent);
    context[0x200]&=~2u;
    assert(!g3_liverpool_depth_receipt(context).writesDepth);
    assert(!g3_liverpool_depth_receipt(context).testsDepth);
    assert(!strcmp(g3_depth_access_text(false,false),"disabled"));
    context[0x12]=context[0x14];
    assert(g3_liverpool_depth_receipt(context).bases==G3DepthBasesSame);
    return 0;
}
