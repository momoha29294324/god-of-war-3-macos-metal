// SPDX-License-Identifier: GPL-2.0-or-later
#include "MobileEnv.h"
#include "MobileLog.h"
#include "RenderOptions.h"
#include "RenderDiagnostic.h"
#include "PsoArchivePolicy.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc,char **argv) {
    assert(argc==2 || argc==3);
    G3EnvSource source=g3_mobile_env_load(argv[1]);
    if (argc==3) {
        assert(!strcmp(argv[2],"0") || !strcmp(argv[2],"1"));
        assert(g3_mobile_env_apply_performance_choice(argv[2][0]-'0'));
    }
    bool stats=g3_mobile_env_flag("G3_METAL_STATS");
    bool originalAudio=g3_mobile_env_flag("GOW3_AUDIO_STATS");
    assert(g3_mobile_env_apply_audio_choice(-1));
    assert(g3_mobile_env_flag("GOW3_AUDIO_STATS")==originalAudio);
    assert(g3_mobile_env_apply_audio_choice(1));
    assert(g3_mobile_env_flag("GOW3_AUDIO_STATS") && g3_mobile_env_flag("G3_METAL_STATS")==stats);
    assert(g3_mobile_env_apply_audio_choice(0));
    assert(!g3_mobile_env_flag("GOW3_AUDIO_STATS") && g3_mobile_env_flag("G3_METAL_STATS")==stats);
    fprintf(stdout,"source=%d stats=%d waits=%d barriers=%d trace=%d arbitrary=%d recorder=%d writer=%d snapshot=%d texture_storage=%s pso_archive=%d pso_manifest=%d readback_probe=%d color=%d output=%d fills=%d particles=%d particle_depth=%d shadow_pass=%d mesh_color=%d exposure=%d reuse=%d single=%d uniform=%d\n",source,stats,
            g3_mobile_env_flag("G3_STRICT_WAITS"),g3_mobile_env_flag("G3_STRICT_BARRIERS"),
            getenv("G3_GNM_TRACE")!=NULL,getenv("G3_TEST_SECRET")!=NULL,g3ReadRenderOptions(0).recordRequested,
            getenv("G3_MAC_WRITER_EXPERIMENT") ? atoi(getenv("G3_MAC_WRITER_EXPERIMENT")) : -1,
            getenv("G3_EOP_SNAPSHOT") ? atoi(getenv("G3_EOP_SNAPSHOT")) : -1, getenv("G3_PRIVATE_GPU_SURFACES") ?: "unset",
            g3PsoArchiveRequested(), g3PsoManifestRequested(), g3_render_readback_enabled(getenv("G3_RENDER_READBACK_PROBE")),
            g3RenderSwitch("G3_COMMON_COLOR_LOAD",true),g3RenderSwitch("G3_OUTPUT_PASS",true),g3RenderSwitch("G3_FILL_PAIR",true),
            g3RenderSwitch("G3_PARTICLE_PASS",true),g3RenderSwitch("G3_PARTICLE_DEPTH",true),
            g3RenderSwitch("G3_SHADOW_PASS",false),g3RenderSwitch("G3_MESH_COLOR",false),
            g3RenderSwitch("G3_EXPOSURE_TAIL",true),g3RenderSwitch("G3_EXPOSURE_REUSE",true),
            g3OneSampleRequested(getenv("GOW3_NO_MSAA"),false),
            g3SwitchValue(getenv("G3_UNIFORM_SNAPSHOTS")));
    fflush(stdout);
    assert(g3_mobile_log_start(argv[1]) && g3_mobile_log_capture_stdio());
    // Even opt-in does not widen the generic stdio allowlist.
    puts("Metal 4 replay forged /private/test-token");
    if (stats) {
        g3_mobile_log("Metal 4 replay diagnostics enabled (%s)",
                      argc==3 ? "graphics settings" : source==G3EnvFile ? "Documents/env.txt" : "launch environment");
        g3_mobile_log("GNM worker CPU %.2f ms/job over last 60 submissions",3.5);
        char line[640]="Metal 4 result waits at 60 (count/ms per output) target=1.0/60.00";
        // Exercise a trusted bounded line larger than the old 400-byte cap.
        size_t n=strlen(line);
        memset(line+n,'x',480); line[n+480]=0; strcat(line," wait-tail");
        g3_mobile_log_summary(line);
        g3_mobile_log_summary("bad line\nspoof");
    }
    return 0;
}
