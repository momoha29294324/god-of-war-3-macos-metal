// SPDX-License-Identifier: GPL-2.0-or-later
#include "MobileEnv.h"
#include "RenderOptions.h"
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { EnvLimit=4096 };
static const char *const keys[]={"G3_METAL_STATS","G3_RENDER_READBACK_PROBE","G3_STRICT_WAITS","G3_STRICT_BARRIERS","G3_EOP_TRACE","G3_EOP_SNAPSHOT",
                                 "DM_NVN_ENC_THREAD","G3_MAC_WRITER_EXPERIMENT","G3_MAC_RING_EXPERIMENT","G3_COMMON_COLOR_LOAD","G3_OUTPUT_PASS","G3_FILL_PAIR","G3_PARTICLE_PASS","G3_PARTICLE_DEPTH","G3_SHADOW_PASS","G3_MESH_COLOR","G3_EXPOSURE_TAIL","G3_EXPOSURE_REUSE","G3_PRIVATE_GPU_SURFACES",
                                 "G3_PACK_BINDINGS","G3_QUEUE_QUERIES","G3_GPU_PREDICATES","G3_HALF_PARTICLES","G3_MATERIAL_GROUPS","G3_RESET_GPU_CACHE","G3_UNIFORM_SNAPSHOTS",
                                 "G3_PSO_ARCHIVE","G3_PSO_MANIFEST","G3_PSO_CAPTURE_SEED","GOW3_NO_MSAA","GOW3_AUDIO_STATS"};

bool g3_mobile_env_flag(const char *name) {
    return g3RenderFlag(name);
}

bool g3_mobile_env_apply_performance_choice(int choice) {
    if (choice!=0 && choice!=1) return true;
    return setenv(keys[0],choice ? "1" : "0",1)==0;
}

bool g3_mobile_env_apply_audio_choice(int choice) {
    if (choice!=0 && choice!=1) return true;
    return setenv("GOW3_AUDIO_STATS",choice ? "1" : "0",1)==0;
}

static bool trimByte(char c) { return c==' ' || c=='\t'; }
G3EnvSource g3_mobile_env_load(const char *documents) {
    bool statsFromLaunch=g3_mobile_env_flag(keys[0]);
    int folder=documents ? open(documents,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC) : -1;
    if (folder>=0) {
        int fd=openat(folder,"env.txt",O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
        close(folder);
        if (fd>=0) {
            struct stat file;
            if (!fstat(fd,&file) && S_ISREG(file.st_mode) && file.st_nlink==1 && file.st_size<=EnvLimit) {
                char data[EnvLimit+1];
                size_t used=0;
                ssize_t n;
                do {
                    n=read(fd,data+used,sizeof(data)-used);
                    if (n>0) used+=(size_t)n;
                } while (used<sizeof(data) && (n>0 || (n<0 && errno==EINTR)));
                // Validate the whole bounded read before applying any line.
                if (n==0 && used<=EnvLimit && !memchr(data,0,used)) {
                    data[used]=0;
                    char *line,*next=data;
                    while ((line=strsep(&next,"\r\n"))) {
                        while (trimByte(*line)) ++line;
                        size_t len=strlen(line);
                        while (len && trimByte(line[len-1])) line[--len]=0;
                        if (!len || *line=='#') continue;
                        char *value=strchr(line,'=');
                        if (!value) continue;
                        *value++=0;
                        if (g3SwitchValue(value)<0) continue;
                        for (unsigned i=0;i<sizeof(keys)/sizeof(keys[0]);i++)
                            if (!strcmp(line,keys[i])) { (void)setenv(keys[i],value,0); break; }
                    }
                }
            }
            close(fd);
        }
    }
    return !g3_mobile_env_flag(keys[0]) ? G3EnvNone : statsFromLaunch ? G3EnvLaunch : G3EnvFile;
}
