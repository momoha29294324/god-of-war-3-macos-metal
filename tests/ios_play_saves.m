// SPDX-License-Identifier: GPL-2.0-or-later
#import "../packaging/ios/PlaySaves.h"
#include "../src/runtime_savedata.c"
#include <assert.h>

int32_t *runtime_errno(void) { return &errno; }
int32_t runtime_guest_errno(int e) { return e; }
uintptr_t runtime_lookup(const RuntimeExport *table,size_t count,const char *name) { return 0; }

int main(int argc, const char **argv) {
    @autoreleasepool {
        assert(argc==4);
        NSString *user=@(argv[1]), *docs=@(argv[2]);
        BOOL opening=!strcmp(argv[3],"opening");
        if (strcmp(argv[3],"private")) {
            NSString *error=g3PreparePlaySaves(user,docs,opening);
            if (error) { fprintf(stderr,"%s\n",error.UTF8String); return 1; }
        }
        runtime_file_configure(".",user.fileSystemRepresentation);
        runtime_savedata_configure("CUSA01740");
        assert(!save_initialize(NULL));
        DirName slot={"AUTOSAVE"};
        MountResult mountInfo;
        Mount2 request={.user=1,.dir=&slot,.mode=MODE_CREATE2};
        assert(!save_mount2(&request,&mountInfo));
        char value=opening ? 'O' : 'F', data=0;
        int fd=runtime_file_open("/savedata0/SAVEDATA",mountInfo.status ? 0x202 : 0,0600);
        assert(fd>=3);
        if (mountInfo.status) assert(runtime_file_write(fd,&value,1)==1);
        assert(runtime_file_pread(fd,&data,1,0)==1 && data==value);
        assert(!runtime_file_close(fd));
        assert(!save_umount(&mountInfo.point));
        assert(!memory_setup(1,1,NULL));
        if (mountInfo.status) assert(!memory_set(1,&value,1,0));
        assert(!memory_get(1,&data,1,0) && data==value);
        SearchCond cond={.user=1};
        SearchResult results={0};
        assert(!save_search(&cond,&results) && results.hits==1);
        return 0;
    }
}
