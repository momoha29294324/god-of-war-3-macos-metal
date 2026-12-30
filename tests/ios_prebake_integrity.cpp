// SPDX-License-Identifier: GPL-2.0-or-later
#include "PrebakeIndex.h"
#include <fcntl.h>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <string>

int main() {
    char path[]="/tmp/g3-prebake-auth.XXXXXX";
    int fd=mkstemp(path);
    assert(fd>=0);
    G3PrebakeIndex::Header h{};
    std::memcpy(h.magic,"G3PREB01",8);h.routes=h.objects=1;
    G3PrebakeIndex::Route r{13,0,0};
    G3PrebakeIndex::Object o{};
    o.vertex=G3PrebakeIndex::SingleFragment;
    assert(o.stage()==G3PrebakeIndex::Fragment && o.acceptsDraw(false,true));
    assert(!o.acceptsDraw(true,true) && !o.acceptsDraw(false,false));
    o.vertex=G3PrebakeIndex::Compute;
    assert(!o.acceptsDraw(true,true) && !o.acceptsDraw(false,true));
    o.vertex=G3PrebakeIndex::Fragment;
    assert(o.acceptsDraw(false,true) && o.acceptsDraw(false,false));
    unsigned char gcn[8]={'G','C','N','S',1},metal[8]={'M','T','L','B',1};
    const size_t prefix=sizeof h+sizeof r+sizeof o;
    o.owner=13;o.blobOffset=prefix;o.libraryOffset=prefix+8;o.blobBytes=o.libraryBytes=o.codeBytes=8;
    o.blobHash=G3PrebakeIndex::digest(gcn,8);o.libraryHash=G3PrebakeIndex::digest(metal,8);
    unsigned char idx[prefix];
    std::memcpy(idx,&h,sizeof h);std::memcpy(idx+sizeof h,&r,sizeof r);
    std::memcpy(idx+sizeof h+sizeof r,&o,sizeof o);
    assert(write(fd,idx,prefix)==ssize_t(prefix) && write(fd,gcn,8)==8 && write(fd,metal,8)==8);
    auto expected=G3PrebakeIndex::digest(idx,prefix);
    G3PrebakeIndex retained;
    assert(retained.load(fd,0,prefix+16,expected.data()));
    std::vector<uint8_t> out;
    assert(retained.payload(o.libraryOffset,8,o.libraryHash,out));
    // A valid-looking replacement object offset must fail its signed table hash.
    o.libraryOffset=prefix;
    assert(pwrite(fd,&o,sizeof o,sizeof h+sizeof r)==ssize_t(sizeof o));
    G3PrebakeIndex changed;
    assert(!changed.load(fd,0,prefix+16,expected.data()));
    // A new file under the identical name cannot change the retained descriptor.
    assert(unlink(path)==0);
    int replacement=open(path,O_RDWR|O_CREAT|O_EXCL,0600);
    assert(replacement>=0 && write(replacement,gcn,8)==8);
    assert(retained.payload(prefix+8,8,G3PrebakeIndex::digest(metal,8),out));
    // In-place changes are caught by the trusted payload hash, not by inode alone.
    assert(pwrite(fd,gcn,8,prefix+8)==8);
    assert(!retained.payload(prefix+8,8,G3PrebakeIndex::digest(metal,8),out));
    close(replacement);close(fd);unlink(path);
}
