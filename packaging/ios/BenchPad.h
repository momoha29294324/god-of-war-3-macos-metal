// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <errno.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>

typedef struct {
    uint32_t buttons,hold,lx,ly,rx,ry;
} G3BenchPad;
_Static_assert(sizeof(G3BenchPad)==6*sizeof(uint32_t),"mac_battle.py PAD_PACKET");

// One local datagram per command. A seventh word makes a truncated oversized
// message distinguishable from an exact six-word packet. Never wait on input
// in the output callback. Zero means no new command, -1 a protocol/I/O error.
static inline int g3ReadBenchPad(int fd, G3BenchPad *command) {
    uint32_t packet[7];
    ssize_t bytes;
    do {
        bytes=recv(fd,packet,sizeof(packet),MSG_DONTWAIT);
    } while (bytes<0 && errno==EINTR);
    if (bytes<0) return (errno==EAGAIN || errno==EWOULDBLOCK) ? 0 : -1;
    if (bytes!=sizeof(*command) || !packet[1] ||
        (packet[2]|packet[3]|packet[4]|packet[5])>255u) {
        errno=EPROTO;
        return -1;
    }
    memcpy(command,packet,sizeof(*command));
    return 1;
}
