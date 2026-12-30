// SPDX-License-Identifier: GPL-2.0-or-later
/* Exercise the positive chronology through production ImageFS, not a fake log. */
#include "runtime.h"
#include <assert.h>
#include <string.h>
int main(int argc,char **argv) {
    assert(argc==3);
    assert(runtime_file_attach_romfs(argv[1])==0);
    runtime_file_configure(argv[1],argv[2]);
    assert(runtime_file_open("/app0/EXEC/MISSING.bin",0,0)<0);
    int fd=(int)runtime_file_open("/app0/EXEC/SYNTHETIC_A.bin",0,0);
    assert(fd>=3);
    char b[8]={0};
    assert(runtime_file_pread(fd,b,2,4)==2 && !memcmp(b,"ef",2));
    assert(runtime_file_pread(fd,b,2,9)==0);
    runtime_file_close(fd);
    assert(runtime_file_pread(fd,b,2,0)<0);
    fd=(int)runtime_file_open("/app0/EXEC/SYNTHETIC_B.bin",0,0);
    assert(fd>=3 && runtime_file_read(fd,b,3)==3 && !memcmp(b,"xyz",3));
    runtime_file_close(fd);
    return 0;
}
