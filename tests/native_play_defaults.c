// SPDX-License-Identifier: GPL-2.0-or-later
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include "MobilePlayDefaults.h"
#include "RenderOptions.h"
#include <assert.h>
#include <string.h>
#if defined(__APPLE__) && TARGET_OS_OSX && defined(__aarch64__)
#include "../src/mac_play_worker.h"

static void *read_worker_qos(void *arg) {
    *(qos_class_t *)arg=qos_class_self();
    return NULL;
}

static void check_worker_qos(void) {
    const char *jobs[]={"WorkerThread0", "WorkerThread1", "WorkerThread2"};
    for (size_t i=0;i<sizeof(jobs)/sizeof(*jobs);i++) assert(mac_play_utility_worker(jobs[i]));
    const char *other[]={"WorkerThread3", "WorkerThread4", "WorkerThread", "WorkerThread5", "WorkerThread00", "WorkerThread1a",
                         "brbDriver", "my_decode_thread", "Game:Main", "guest"};
    for (size_t i=0;i<sizeof(other)/sizeof(*other);i++) assert(!mac_play_utility_worker(other[i]));

    pthread_attr_t attr;
    assert(!pthread_attr_init(&attr));
    qos_class_t qos;
    int relative;
    assert(!pthread_attr_set_qos_class_np(&attr,QOS_CLASS_DEFAULT,0));
    assert(!mac_play_worker_attr(&attr,0));
    assert(!mac_play_worker_attr(&attr,2));
    assert(!mac_play_worker_attr(&attr,6));
    assert(!pthread_attr_get_qos_class_np(&attr,&qos,&relative));
    assert(qos==QOS_CLASS_DEFAULT && !relative);
    assert(!mac_play_worker_attr(&attr,4));
    pthread_t worker;
    assert(!pthread_create(&worker,&attr,read_worker_qos,&qos));
    assert(!pthread_join(worker,NULL));
    assert(qos==QOS_CLASS_UTILITY);
    assert(!pthread_attr_destroy(&attr));
}
#endif
// Exercise the actual one-shot vendor reader used by Replay (unrelated
// segment state is inert here), not just the environment string.
#include <stdint.h>
static unsigned g_cb,g_cut_copy,g_rt_merged;
static uint64_t g_stat_draw,g_cut_draw0;
#define MLOG(...) ((void)0)
#include "third_party/nxnative/dm/gfx/nvn/cut_policy.inc"
int main(int argc,char **argv) {
    assert(argc<=2);
#if defined(__APPLE__) && TARGET_OS_OSX && defined(__aarch64__)
    if (argc==1) check_worker_qos();
#endif
    const char *override=argc==2 ? argv[1] : NULL;
    _Static_assert(G3_NATIVE_PLAY_AHEAD_DRAWS==224,"Play must share the same recorder threshold");
    const char *expected=override ? override : "128";
    const int first=atoi(expected);
    unsetenv("G3_TEXTURE_USAGE");
    unsetenv("DM_NVN_PASS_SPLIT");
    unsetenv("PS4_GNM_CP_QOS");
    if (override) assert(!setenv("DM_NVN_PASS_SPLIT",override,1));
    assert(g3InstallNativePlayPassDefault());
    assert(g3SwitchValue(NULL)==-1 && g3SwitchValue("bad")==-1 && g3SwitchValue("")==-1);
    assert(g3SwitchValue("0")==0 && g3SwitchValue("1")==1);
    assert(!g3OneSampleRequested(NULL,false) && !g3OneSampleRequested("0",false) &&
           !g3OneSampleRequested("bad",false) && g3OneSampleRequested("1",false) &&
           !g3OneSampleRequested("1",true));
    assert(g3InstallMobilePlayDefaults());
    assert(pass_split_draws()==first);
    assert(!sub_cut_ready() && cut_busy_limit()==1 && pass_split_max()==2);
    assert(!strcmp(getenv("G3_TEXTURE_USAGE"),"exact-color"));
    assert(!strcmp(getenv("DM_NVN_PASS_SPLIT"),expected));
    assert(!strcmp(getenv("PS4_GNM_CP_QOS"),"1"));
    assert(!setenv("G3_TEXTURE_USAGE","adaptive",1));
    assert(!setenv("DM_NVN_PASS_SPLIT","256",1));
    assert(!setenv("PS4_GNM_CP_QOS","0",1));
    assert(g3InstallMobilePlayDefaults());
    assert(!strcmp(getenv("G3_TEXTURE_USAGE"),"adaptive"));
    assert(!strcmp(getenv("DM_NVN_PASS_SPLIT"),"256"));
    assert(!strcmp(getenv("PS4_GNM_CP_QOS"),"0"));
    assert(!setenv("G3_TEXTURE_USAGE","",1));
    assert(g3InstallMobilePlayDefaults());
    assert(!strcmp(getenv("G3_TEXTURE_USAGE"),""));
    assert(!setenv("DM_NVN_PASS_SPLIT","127",1));
    assert(pass_split_draws()==first); // only first read is effective
}
