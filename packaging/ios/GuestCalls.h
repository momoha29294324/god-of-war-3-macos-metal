// SPDX-License-Identifier: GPL-2.0-or-later
// Launch-time alternatives for two hot paths between guest and host code.
// Included by the generated static dispatcher (native.py).
#pragma once

static int g3_switch(const char *name) {
    const char *value=getenv(name);
    return value && value[0]=='1';
}

// G3_HOST_CALLS=1: a call through a pointer to a host function runs it at once,
// like call_import does for its stubs, without a _setjmp and a dispatch loop.
// The sentinel return addresses of cpu.c and run_translated are not functions.
static int g3_host_call(BbCpu *cpu,uint64_t target) {
    static int direct=-1;
    if (direct<0) direct=g3_switch("G3_HOST_CALLS");
    if (!direct || target<UINT64_C(0x100000000) || target>=UINT64_C(0x0000700000000000)) return 0;
    __atomic_add_fetch(&host_calls,1,__ATOMIC_RELAXED);
    cpu->rip=target;
    bbcpu_call_host_at_rip(cpu); // pops the return address into rip
    return 1;
}

// The guest's job wait: cmp dword [rdi],0 / jne, with nothing in the loop.
// The load-exclusive arms the monitor, so the store that ends the wait also ends
// WFE. An interrupt ends it too. Same acquire load, same result as the spin.
static void g3_job_wait(BbCpu *cpu) {
    const uint64_t address=cpu->r[RDI];
#if defined(__aarch64__)
    if (!(address&3)) {
        const uint32_t *word=(const uint32_t *)(uintptr_t)address;
        for (unsigned i=0;i<64;++i) if (!__atomic_load_n(word,__ATOMIC_ACQUIRE)) goto done;
        for (;;) {
            uint32_t value;
            __asm__ volatile("ldaxr %w0,[%1]" : "=r"(value) : "r"(word) : "memory");
            if (!value) { __asm__ volatile("clrex" ::: "memory"); break; }
            __asm__ volatile("wfe" ::: "memory");
        }
        goto done;
    }
#endif
    while (bb_load(address,4)) {}
done:
    cpu->rip=bb_load(cpu->r[RSP],8);
    cpu->r[RSP]+=8;
}

// G3_JOB_WAIT=1. The offset moves between game versions, the code hash does not.
static RcFn g3_guest_wait(uint64_t offset,uint64_t size,uint64_t hash,RcFn fn) {
    static int on=-1;
    if (on<0) on=g3_switch("G3_JOB_WAIT");
    if (!on || size!=30 || hash!=UINT64_C(0x38895fc2a56950a3)) return fn;
    printf("Guest job wait: 0x%llx waits for an event\n",(unsigned long long)offset);
    return g3_job_wait;
}
