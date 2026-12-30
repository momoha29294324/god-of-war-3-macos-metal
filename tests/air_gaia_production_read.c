// SPDX-License-Identifier: GPL-2.0-or-later
#include "runtime.h"
#include <assert.h>
#include <stdlib.h>
int main(int argc,char **argv) {
    assert(argc==3);
    runtime_file_configure(argv[1],argv[1]);
    assert(!runtime_file_mount("/savedata0",argv[2]));
    char *buf=malloc(278528);
    assert(buf);
    int fd=runtime_file_open("/savedata0/OTHER",0,0);
    assert(fd>=3 && runtime_file_pread(fd,buf,278528,0)==278528);
    assert(!runtime_file_close(fd));
    fd=runtime_file_open("/savedata0/SAVEDATA",0,0);
    assert(fd>=3 && runtime_file_pread(fd,buf,278528,0)==278528);
    assert(!runtime_file_close(fd));
    free(buf);
    return 0;
}
