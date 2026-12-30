/* SPDX-License-Identifier: GPL-2.0-or-later
 * Exercise the real Metal-window resolver with controlled VMA changes. */
#undef NDEBUG
#define G3_AIR_NATIVE_DUAL_PADDED_PROOF 1
#include "../src/runtime_memory.c"
#include <assert.h>
#include <sched.h>
#include <stdatomic.h>

int32_t *runtime_errno(void) { abort(); }
uintptr_t runtime_lookup(const RuntimeExport *table,size_t count,const char *name) {
    (void)table; (void)count; (void)name; abort();
}
_Noreturn void gow3_ios_stop(const char *reason) { fprintf(stderr,"unexpected stop: %s\n",reason); abort(); }
void gow3_ios_post_stop(const char *reason) { fprintf(stderr,"unexpected stop: %s\n",reason); abort(); }

static const uintptr_t base=UINT64_C(0x4000000000);
static const uintptr_t alias=UINT64_C(0x4000100000);
static const uintptr_t edge=UINT64_C(0x4000200000);
static uint64_t total(void) { return POOL_SIZE+FLEX_SPAN; }

static int backing(void) {
    char name[]="/tmp/g3-window-XXXXXX";
    int fd=mkstemp(name);
    assert(fd>=0);
    assert(!unlink(name));
    assert(!ftruncate(fd,(off_t)total()));
    return fd;
}
static void insert(size_t i,uintptr_t lo,uintptr_t hi,int kind,int prot,uint64_t physical) {
    assert(!vma_insert(i,(Vma){lo,hi,kind,prot,0,physical}));
}
static void fixture(void) {
    int fd=backing();
    write_lock();
    pool_fd=fd;
    insert(0,base,base+2*PAGE,KIND_DIRECT,3,2*PAGE);
    insert(1,base+2*PAGE,base+3*PAGE,KIND_DIRECT,1,4*PAGE);
    insert(2,base+3*PAGE,base+4*PAGE,KIND_DIRECT,1,10*PAGE);
    insert(3,base+5*PAGE,base+6*PAGE,KIND_RESERVED,0,0);
    insert(4,alias,alias+2*PAGE,KIND_DIRECT,3,2*PAGE);
    insert(5,edge,edge+2*PAGE,KIND_DIRECT,1,total()-PAGE);
    write_unlock();
}
static int resolve(uintptr_t address,uint64_t size,uint64_t expected) {
    uint64_t physical=UINT64_MAX,capacity=0;
    int fd=runtime_memory_metal_window(address,size,&physical,&capacity);
    assert(fd>=0 && physical==expected && capacity==total());
    return fd;
}
static void rejected(uintptr_t address,uint64_t size) {
    uint64_t physical=UINT64_MAX,capacity=UINT64_MAX;
    assert(runtime_memory_metal_window(address,size,&physical,&capacity)<0);
}
static int cached(uintptr_t address,uint64_t size,uint64_t expected) {
    uint64_t physical=UINT64_MAX,capacity=0;
    int fd=metal_cache_get(address,size,&physical,&capacity);
    if (fd>=0) assert(physical==expected && capacity==total());
    return fd;
}

static void basic(void) {
    int fd=resolve(base+128,1024,2*PAGE+128);
    /* The whole validated VMA may serve later vertex channels. */
    assert(cached(base+PAGE,1024,3*PAGE)==fd);
    assert(resolve(base+PAGE,1024,3*PAGE)==fd);
    assert(resolve(alias+128,1024,2*PAGE+128)==fd); /* VA alias */

    /* Physically contiguous adjacent VMAs may cross; only the checked span
     * is cached as a multi-VMA entry. */
    uintptr_t cross=base+2*PAGE-64;
    assert(resolve(cross,128,4*PAGE-64)==fd);
    assert(cached(cross,128,4*PAGE-64)==fd);
    assert(cached(cross,129,0)<0);
    rejected(base+3*PAGE-64,128); /* adjacent but discontinuous physical pages */
    rejected(base+4*PAGE,1);      /* hole */
    rejected(base+5*PAGE,1);      /* reserved */
    rejected(0,1);
    rejected(base,0);
    rejected(UINTPTR_MAX-3,8);

    /* A VMA extending beyond the backing must not enlarge the cached span. */
    assert(resolve(edge+PAGE-32,32,total()-32)==fd);
    assert(cached(edge+PAGE-32,33,0)<0);
    rejected(edge+PAGE-32,33);
    rejected(edge+PAGE,1);
}

static void generation(void) {
    int fd=resolve(base+32,128,2*PAGE+32);
    uint64_t old=runtime_memory_metal_generation();
    write_lock();
    vmas[0].phys=7*PAGE;
    /* An exclusive owner is already inside a write generation: it must
     * bypass the cache without recursively locking or publishing an entry. */
    assert(runtime_memory_metal_generation()&1);
    assert(cached(base+32,128,0)<0);
    assert(resolve(base+32,128,7*PAGE+32)==fd);
    assert(cached(base+32,128,0)<0);
    write_unlock();
    assert(runtime_memory_metal_generation()>old);
    assert(resolve(base+32,128,7*PAGE+32)==fd);
    assert(cached(base+32,128,7*PAGE+32)==fd);
    /* The existing region-cache diagnostic switch also disables this cache. */
    __atomic_store_n(&runtime_disabled_optimizations,1,__ATOMIC_RELEASE);
    write_lock(); vmas[0].phys=8*PAGE; write_unlock();
    assert(resolve(base+32,128,8*PAGE+32)==fd);
    assert(cached(base+32,128,0)<0);
    __atomic_store_n(&runtime_disabled_optimizations,0,__ATOMIC_RELEASE);
    assert(resolve(base+32,128,8*PAGE+32)==fd);
    assert(cached(base+32,128,8*PAGE+32)==fd);
    write_lock(); vmas[0].prot=0; write_unlock();
    rejected(base+32,128); /* protection invalidates the entry */
    write_lock(); vmas[0].prot=2; write_unlock(); /* write implies read on host */
    assert(resolve(base+32,128,8*PAGE+32)==fd);
    write_lock(); vma_erase(0,1); write_unlock();
    rejected(base+32,128);
    assert(resolve(alias+32,128,2*PAGE+32)==fd);
}

static void lifetime(void) {
    int first=resolve(base+32,128,2*PAGE+32);
    int second=backing();
    assert(second!=first);
    const uint8_t old=0x31,next=0x72;
    assert(pwrite(first,&old,1,(off_t)(2*PAGE+32))==1);
    assert(pwrite(second,&next,1,(off_t)(9*PAGE+32))==1);
    /* The manager has no public teardown/reset. Simulate replacement under
     * its write lock, preserving its monotonic generation across lifetimes. */
    write_lock(); pool_fd=second; vmas[0].phys=9*PAGE; close(first); write_unlock();
    int fd=resolve(base+32,128,9*PAGE+32);
    assert(fd==second);
    uint8_t byte=0;
    assert(pread(fd,&byte,1,(off_t)(9*PAGE+32))==1 && byte==next);
    write_lock(); vma_count=0; close(pool_fd); pool_fd=-1; write_unlock();
    rejected(base+32,128);
    int third=backing();
    write_lock(); pool_fd=third; insert(0,base,base+PAGE,KIND_DIRECT,1,11*PAGE); write_unlock();
    assert(resolve(base+32,128,11*PAGE+32)==third);
}

static void real_mapping(void) {
    /* Mac Play must work without the mobile temporary directory. */
    assert(!unsetenv("TMPDIR"));
    int64_t physical=-1;
    assert(!direct_allocate(0,(int64_t)POOL_SIZE,8*PAGE,PAGE,3,&physical));
    assert(fcntl(pool_fd,F_GETFD)==FD_CLOEXEC);
    void *p=NULL,*a=NULL;
    assert(!direct_map(&p,4*PAGE,3,0,physical,0));
    assert(!direct_map(&a,2*PAGE,3,0,physical,0));
    assert(resolve((uintptr_t)p+32,128,(uint64_t)physical+32)==pool_fd);
    assert(resolve((uintptr_t)a+32,128,(uint64_t)physical+32)==pool_fd);
    uintptr_t src=(uintptr_t)p, cb0=src+2*PAGE, cb1=src+3*PAGE;
    G3DualPixel clear;
    const uint32_t solid=0x98765432;
    memset_pattern4(p,&solid,2*PAGE);
    uint32_t uniform=0;
    uint64_t uniformPhysical=UINT64_MAX;
    assert(runtime_memory_uniform32(src,2*PAGE,&uniform,&uniformPhysical));
    assert(uniform==solid && uniformPhysical==(uint64_t)physical);
    assert(!runtime_memory_uniform32(src,0,&uniform,NULL));
    assert(!runtime_memory_uniform32(src+1,16,&uniform,NULL));
    assert(!runtime_memory_uniform32(UINTPTR_MAX-3,8,&uniform,NULL));
    assert(g3PlayDualLease(cb0,cb1,src,2*PAGE,NULL));
    assert(g3PlayDualLease(cb0,cb1,src,2*PAGE,&clear) && clear.uniform && clear.pixel==solid);
    assert(g3ReadDualPixel(src,2*PAGE,&clear) && clear.uniform && clear.pixel==solid);
    assert(!g3PlayDualLease(cb0,(uintptr_t)a,src,2*PAGE,&clear));
    assert(!g3ReadDualPixel(src,7,&clear) && !g3ReadDualPixel(UINTPTR_MAX-3,8,&clear));
    ((uint8_t *)p)[2*PAGE-1]^=1;
    assert(!runtime_memory_uniform32((uintptr_t)a,2*PAGE,&uniform,NULL));
    assert(g3PlayDualLease(cb0,cb1,src,2*PAGE,&clear) && !clear.uniform);
    memset((uint8_t *)p+4096,0,2*PAGE-4096);
    assert(g3ReadDualPixel(src,2*PAGE,&clear) && !clear.uniform);
    memset(p,0,2*PAGE);
    ((uint8_t *)p)[32]=0x45;
    assert(((uint8_t *)a)[32]==0x45);
    uint8_t out[128];
    uintptr_t va=(uintptr_t)p+32;
    assert(runtime_memory_metal_snapshot(va,out,sizeof(out)) && out[0]==0x45);
    /* A cached translation only caches the mapping, not guest contents. */
    assert(cached(va,sizeof(out),(uint64_t)physical+32)==pool_fd);
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    assert(runtime_memory_metal_matches(va,(const void *)va,sizeof(out)));
    // Read disjoint spans through two aliases. Stop on an invalid span
    // without touching the later destination, and resample on every batch.
    uint8_t got[3]={0,0,0};
    G3StageRead spans[]={{va,got,1},{(uintptr_t)a+32,got+1,1},{va,got+2,1}};
    assert(runtime_memory_metal_stage(spans,3)==3 && !memcmp(got,"EEE",3));
    ((uint8_t *)a)[32]=0x32;
    spans[1].address=UINTPTR_MAX;
    assert(runtime_memory_metal_stage(spans,3)==1 && !memcmp(got,"2EE",3));
    spans[1].address=va;
    spans[1].bytes=G3StageReadBytes+1;
    assert(runtime_memory_metal_stage(spans,3)==1 && !memcmp(got,"2EE",3));
    assert(!runtime_memory_metal_stage(spans,G3StageReadLimit+1));
    assert(!runtime_memory_metal_stage(NULL,1));
    ((uint8_t *)a)[32]=0x45;
    /* Unequal alignments, every vector lane and the scalar tail. */
    uint8_t odd[261];
    assert(runtime_memory_metal_snapshot(va+3,odd+1,259));
    for (unsigned i=0;i<259;i++) {
        odd[i+1]^=1;
        assert(!runtime_memory_metal_matches(va+3,odd+1,259));
        if (i) assert(runtime_memory_metal_matches(va+3,odd+1,i));
        odd[i+1]^=1;
    }
    out[127]^=0x80;
    assert(!runtime_memory_metal_matches(va,out,sizeof(out)));
    out[127]^=0x80;
    assert(!runtime_memory_metal_matches(0,out,sizeof(out)));
    assert(!runtime_memory_metal_matches(va,NULL,sizeof(out)));
    assert(!runtime_memory_metal_matches(va,out,0));
    assert(!runtime_memory_metal_matches(UINTPTR_MAX-1,out,4));
    assert(!runtime_memory_metal_matches(va,(const void *)(uintptr_t)(UINTPTR_MAX-1),4));
    ((uint8_t *)a)[32]=0x6b;
    assert(!runtime_memory_metal_matches(va,out,sizeof(out)));
    assert(runtime_memory_metal_snapshot(va,out,sizeof(out)) && out[0]==0x6b);
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    runtime_disabled_optimizations|=1;
    write_lock(); write_unlock(); /* Invalidate the prior thread-local entry. */
    assert(cached(va,sizeof(out),0)<0);
    assert(runtime_memory_metal_snapshot(va,out,sizeof(out)) && out[0]==0x6b);
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    assert(cached(va,sizeof(out),0)<0); /* Disabled paths do not populate it. */
    out[127]^=0x80;
    assert(!runtime_memory_metal_matches(va,out,sizeof(out)));
    out[127]^=0x80;
    runtime_disabled_optimizations&=~1;
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    assert(cached(va,sizeof(out),(uint64_t)physical+32)==pool_fd);
    /* A writer already owns the region lock: take the single-VMA path
     * without recursively acquiring the lock or using an odd generation. */
    write_lock();
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    write_unlock();
    ((uint8_t *)a)[32]=0x45;
    size_t completed=999;
    uint64_t landed=UINT64_MAX;
    uint64_t label=UINT64_C(0x1122334455667788);
    assert(runtime_memory_write_backing_tracked((uintptr_t)p+256,&label,sizeof(label),&landed));
    assert(landed==(uint64_t)physical+256 && !memcmp((uint8_t *)a+256,&label,sizeof(label)));
    assert(!runtime_memory_write_backing_tracked(UINTPTR_MAX-3,&label,sizeof(label),&landed));
    assert(landed==UINT64_MAX);
    uint64_t destinations[256]={0};
    uint8_t packed[]={1,2,3,4,5,6,7,8,9,10,11,12};
    uint32_t runs[]={128,4,64,4,130,4};
    assert(runtime_memory_write_backing_runs((uintptr_t)p,runs,3,packed,12,&completed,destinations));
    assert(destinations[0]==(uint64_t)physical+128 && destinations[1]==(uint64_t)physical+64 &&
           destinations[2]==(uint64_t)physical+130);
    assert(completed==3 && !memcmp((uint8_t *)a+128,"\1\2\11\12\13\14",6));
    assert(!memcmp((uint8_t *)a+64,packed+4,4) && ((uint8_t *)a)[68]==0);
    assert(!runtime_memory_write_backing_runs((uintptr_t)p,runs,3,packed,7,&completed,destinations));
    assert(completed==1 && !memcmp((uint8_t *)a+128,packed,4));
    assert(runtime_memory_write_backing_runs(0,NULL,0,NULL,0,&completed,destinations) && !completed);
    assert(!runtime_memory_write_backing_runs(UINTPTR_MAX-100,runs,3,packed,12,&completed,destinations) && !completed);
    assert(!runtime_memory_write_backing_runs((uintptr_t)p,runs,257,packed,12,&completed,destinations) && !completed);
    // Unaligned input, an odd column and a non-monotone physical alias.
    uint32_t pixels[]={324,320,328,332,308};
    uint8_t source[21];
    for (unsigned i=0;i<sizeof(source);i++) source[i]=(uint8_t)(i+5);
    assert(runtime_memory_write_pixels32((uintptr_t)p,pixels,5,source+1,&landed));
    assert(landed==(uint64_t)physical);
    for (unsigned i=0;i<5;i++) assert(!memcmp((uint8_t *)a+pixels[i],source+1+4*i,4));
    assert(!((uint8_t *)a)[307] && !((uint8_t *)a)[312] && !((uint8_t *)a)[336]);
    uint32_t bad[]={384,385};
    assert(!runtime_memory_write_pixels32((uintptr_t)p,bad,2,packed,&landed));
    assert(!runtime_memory_write_pixels32(UINTPTR_MAX-3,pixels,5,source+1,&landed));
    assert(!((uint8_t *)a)[384]);
    assert(!runtime_memory_metal_snapshot(va,out,0));
    assert(!runtime_memory_metal_snapshot(va,NULL,sizeof(out)));
    assert(!runtime_memory_metal_snapshot(UINTPTR_MAX-1,out,4));
    memset((uint8_t *)p+2*PAGE-64,0x77,128);

    /* Real mprotect splits the VMA without changing physical continuity. */
    assert(!kernel_mprotect((uint8_t *)p+2*PAGE,2*PAGE,1));
    assert(runtime_memory_uniform32(cb0,64,&uniform,NULL) && uniform==0x77777777u);
    assert(!runtime_memory_uniform32(cb0,64,&uniform,&uniformPhysical));
    assert(!runtime_memory_uniform32(cb0-64,128,&uniform,&uniformPhysical));
    // A run straddling a read-only page fails before modifying its prefix.
    uint32_t splitPixels[]={144,2*PAGE};
    assert(!runtime_memory_write_pixels32((uintptr_t)p,splitPixels,2,packed,&landed));
    assert(!((uint8_t *)a)[144]);
    uint32_t protected_runs[]={144,4,2*PAGE-2,4,160,4};
    assert(!runtime_memory_write_backing_runs((uintptr_t)p,protected_runs,3,packed,12,&completed,destinations));
    assert(destinations[0]==(uint64_t)physical+144);
    assert(completed==1 && !memcmp((uint8_t *)a+144,packed,4));
    assert(((uint8_t *)a)[160]==0 && ((uint8_t *)a)[2*PAGE-2]==0x77);
    assert(resolve((uintptr_t)p+2*PAGE-64,128,(uint64_t)physical+2*PAGE-64)==pool_fd);
    assert(runtime_memory_metal_snapshot((uintptr_t)p+2*PAGE-64,out,sizeof(out)));
    for (size_t i=0;i<128;i++) assert(out[i]==0x77);
    assert(runtime_memory_metal_matches((uintptr_t)p+2*PAGE-64,out,sizeof(out)));
    assert(runtime_memory_metal_matches((uintptr_t)p+2*PAGE,out+64,64)); /* read-only is readable */
    /* A cross-VMA match may be a conservative miss even when both sides
     * are readable; disabling the cache exercises the single-VMA path. */
    runtime_disabled_optimizations|=1;
    assert(!runtime_memory_metal_matches((uintptr_t)p+2*PAGE-64,out,sizeof(out)));
    assert(runtime_memory_metal_matches((uintptr_t)p+2*PAGE-1,out,1));
    runtime_disabled_optimizations&=~1;
    assert(!kernel_mprotect((uint8_t *)p+2*PAGE,PAGE,0));
    assert(!runtime_memory_uniform32(cb0,64,&uniform,NULL));
    assert(runtime_memory_metal_snapshot((uintptr_t)p+2*PAGE-64,out,sizeof(out)));
    for (size_t i=0;i<128;i++) assert(out[i]==(i<64 ? 0x77 : 0));
    G3StageRead split[]={{(uintptr_t)p+2*PAGE-1,got,1},{(uintptr_t)p+2*PAGE,got+1,1}};
    assert(runtime_memory_metal_stage(split,2)==2 && got[0]==0x77 && !got[1]);
    /* Snapshot zero-fills protected pages, but matches must not accept them. */
    assert(!runtime_memory_metal_matches((uintptr_t)p+2*PAGE-64,out,sizeof(out)));
    assert(!runtime_memory_metal_matches((uintptr_t)p+2*PAGE,out+64,1));
    assert(runtime_memory_metal_matches((uintptr_t)p+2*PAGE-1,out,1));
    rejected((uintptr_t)p+2*PAGE-64,128);
    assert(!kernel_mprotect((uint8_t *)p+2*PAGE,PAGE,3));

    /* Replace the same guest addresses with different backing pages. */
    assert(runtime_memory_metal_snapshot(va,out,sizeof(out)) && out[0]==0x45);
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    uint64_t stale=runtime_memory_metal_generation();
    void *again=p;
    assert(!direct_map(&again,4*PAGE,3,MAP_FIXED_FLAG,physical+4*PAGE,0) && again==p);
    assert(resolve((uintptr_t)p+32,128,(uint64_t)physical+4*PAGE+32)==pool_fd);
    assert(resolve((uintptr_t)a+32,128,(uint64_t)physical+32)==pool_fd);
    assert(((uint8_t *)a)[32]==0x45 && ((uint8_t *)p)[32]==0);
    // The remapped source must fail without modifying the destination.
    // The unaffected alias still reads from the original physical page.
    memset(out,0xac,sizeof(out));
    assert(!g3ReadMappedBand(va,physical+32,out,sizeof(out)) && out[0]==0xac);
    assert(g3ReadMappedBand((uintptr_t)a+32,physical+32,out,sizeof(out)) && out[0]==0x45);
    /* A GPU write resolved before remapping must not hit the new mapping.
     * The receipt also stays invalid on failure and reports the actual
     * backing when a current generation permits a store. */
    uint64_t newer=UINT64_C(0x99aabbccddeeff00),receipt=0;
    assert(((uint64_t *)((uint8_t *)p+256))[0]==0);
    assert(!runtime_memory_write_backing_if_generation((uintptr_t)p+256,&newer,sizeof(newer),stale,&receipt));
    assert(receipt==UINT64_MAX && ((uint64_t *)((uint8_t *)p+256))[0]==0);
    assert(!memcmp((uint8_t *)a+256,&label,sizeof(label)));
    uint64_t current=runtime_memory_metal_generation();
    assert(!runtime_memory_write_backing_if_generation((uintptr_t)p+256,&newer,sizeof(newer),current|1,&receipt));
    assert(receipt==UINT64_MAX && ((uint64_t *)((uint8_t *)p+256))[0]==0);
    assert(runtime_memory_write_backing_if_generation((uintptr_t)p+256,&newer,sizeof(newer),current,&receipt));
    assert(receipt==(uint64_t)physical+4*PAGE+256 && !memcmp((uint8_t *)p+256,&newer,sizeof(newer)));
    assert(!memcmp((uint8_t *)a+256,&label,sizeof(label)));
    assert(!runtime_memory_metal_matches(va,out,sizeof(out)));
    assert(runtime_memory_metal_snapshot(va,out,sizeof(out)) && out[0]==0);
    assert(runtime_memory_metal_matches(va,out,sizeof(out)));
    assert(!direct_unmap(p,4*PAGE));
    memset(out,0xac,sizeof(out));
    assert(!runtime_memory_metal_snapshot(va,out,sizeof(out)));
    assert(!runtime_memory_metal_matches(va,out,sizeof(out)));
    for (size_t i=0;i<128;i++) assert(out[i]==0xac);
    rejected((uintptr_t)p+32,128);
    assert(!direct_unmap(a,2*PAGE));
    assert(!direct_release((uint64_t)physical,8*PAGE));
}

static void recycle(void) {
    /* Keep an independent Metal-style alias across release and reuse,
     * above the 32-bit offset range and adjacent to the flexible pool. */
    int64_t offset=-1, top=(int64_t)POOL_SIZE;
    assert(!direct_allocate(top-2*PAGE,top,2*PAGE,PAGE,0,&offset));
    assert(offset==top-2*(int64_t)PAGE);
    uint8_t *window=mmap(NULL,3*PAGE,PROT_READ|PROT_WRITE,MAP_SHARED,pool_fd,offset);
    assert(window!=MAP_FAILED);
    memset(window,0x5a,3*PAGE);
    assert(!direct_release(offset+PAGE,PAGE));
    for (size_t i=0;i<3*PAGE;++i)
        assert(window[i]==((i>=PAGE && i<2*PAGE) ? 0 : 0x5a));
    int64_t next=-1;
    assert(!direct_allocate(offset+PAGE,top,PAGE,PAGE,0,&next));
    assert(next==offset+(int64_t)PAGE);
    void *p=NULL;
    assert(!direct_map(&p,PAGE,3,0,next,0));
    assert(((uint8_t *)p)[0]==0);
    ((uint8_t *)p)[0]=0xc7;
    assert(window[PAGE]==0xc7);
    assert(!direct_unmap(p,PAGE));
    assert(!direct_release(offset,2*PAGE));
    assert(!munmap(window,3*PAGE));
}

enum { THREADS=4, REMAPS=12000 };
static atomic_uint ready,finished;
static void *reader(void *unused) {
    (void)unused;
    resolve(base+64,64,20*PAGE+64); /* populate each thread's own cache */
    atomic_fetch_add_explicit(&ready,1,memory_order_release);
    while (!atomic_load_explicit(&finished,memory_order_acquire)) {
        uint64_t physical=0,capacity=0;
        int fd=runtime_memory_metal_window(base+64,64,&physical,&capacity);
        assert(fd>=0 && capacity==total());
        assert(physical==20*PAGE+64 || physical==21*PAGE+64);
    }
    for (int i=0;i<100;++i) resolve(base+64,64,21*PAGE+64);
    return NULL;
}
static void concurrency(void) {
    write_lock(); vmas[0].phys=20*PAGE; write_unlock();
    pthread_t threads[THREADS];
    for (unsigned i=0;i<THREADS;++i) assert(!pthread_create(&threads[i],NULL,reader,NULL));
    while (atomic_load_explicit(&ready,memory_order_acquire)!=THREADS) sched_yield();
    for (unsigned i=0;i<REMAPS;++i) {
        write_lock(); vmas[0].phys=(20+(i&1))*PAGE; write_unlock();
    }
    atomic_store_explicit(&finished,1,memory_order_release);
    for (unsigned i=0;i<THREADS;++i) assert(!pthread_join(threads[i],NULL));
}

int main(int argc,char **argv) {
    assert(argc==2);
    if (!strcmp(argv[1],"real")) {
        real_mapping();
        recycle();
        if (pool_fd>=0) close(pool_fd);
        free(vmas);
        puts("PASS: Mac Metal window real");
        return 0;
    }
    fixture();
    if (!strcmp(argv[1],"basic")) basic();
    else if (!strcmp(argv[1],"generation")) generation();
    else if (!strcmp(argv[1],"lifetime")) lifetime();
    else if (!strcmp(argv[1],"concurrency")) concurrency();
    else abort();
    if (pool_fd>=0) close(pool_fd);
    free(vmas);
    printf("PASS: Mac Metal window %s\n",argv[1]);
    return 0;
}
