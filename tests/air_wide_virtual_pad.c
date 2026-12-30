// SPDX-License-Identifier: GPL-2.0-or-later
/* Metal-only laboratory: the neutral branch of Controller.m's virtual pad.
 * No host enumeration, keyboard, user integration, input injection or playback. */
#include "runtime.h"
#include "runtime_pad_types.h"
#include <pthread.h>
#include <stdbool.h>
#include <string.h>
#include <time.h>

#if !G3_AIR_WIDE_FIRST_RECT
#error Virtual pad only for the sealed narrow Air probe
#endif
extern int runtime_memory_write_backing(uintptr_t,const void *,uint64_t);
static pthread_mutex_t pad_lock=PTHREAD_MUTEX_INITIALIZER;
static bool initialized,opened,retired;
static ABI int32_t initPad(void) {
    pthread_mutex_lock(&pad_lock);
    initialized=true;
    pthread_mutex_unlock(&pad_lock);
    return 0;
}
static ABI int32_t openPad(int32_t user,int32_t type,int32_t index,const void *options) {
    (void)options; /* stock open does not dereference options */
    pthread_mutex_lock(&pad_lock);
    int32_t result;
    if(!initialized)result=ERR_NOT_INITIALIZED;
    else if(user!=1 || (type!=0 && type!=2) || index || retired)result=ERR_INVALID_ARG;
    else if(opened)result=ERR_ALREADY_OPENED;
    else {opened=true;result=PAD_HANDLE;}
    pthread_mutex_unlock(&pad_lock);
    return result;
}
static int32_t checkLocked(int32_t handle) {
    return handle==PAD_HANDLE && opened ? 0:ERR_INVALID_HANDLE;
}
static ABI int32_t closePad(int32_t handle) {
    pthread_mutex_lock(&pad_lock);
    int32_t result=checkLocked(handle);
    if(!result){opened=false;retired=true;}
    pthread_mutex_unlock(&pad_lock);
    return result;
}
static ABI int32_t resetLight(int32_t handle) {
    pthread_mutex_lock(&pad_lock);
    int32_t result=checkLocked(handle);
    pthread_mutex_unlock(&pad_lock);
    return result;
}
static bool padWrite(void *out,const void *src,size_t length,size_t alignment) {
    const uintptr_t va=(uintptr_t)out;
    return va && !(va&(alignment-1)) && va<=UINTPTR_MAX-length &&
           runtime_memory_write_backing(va,src,length);
}
static ABI int32_t readState(int32_t handle,PadData *out) {
    pthread_mutex_lock(&pad_lock);
    int32_t result=checkLocked(handle);
    if(!result){
        const PadData state={.left_x=128,.left_y=128,.right_x=128,.right_y=128,.orientation={0,0,0,1},
            .timestamp=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000,.connected=1,.connected_count=1};
        if(!padWrite(out,&state,sizeof(state),_Alignof(PadData)))result=ERR_INVALID_ARG;
    }
    pthread_mutex_unlock(&pad_lock);
    return result;
}
static ABI int32_t readPad(int32_t handle,PadData *out,int count) {
    if(count<1 || count>64)return ERR_INVALID_ARG;
    const int32_t result=readState(handle,out);
    return result?result:1;
}
static ABI int32_t info(int32_t handle,ControllerInfo *out) {
    pthread_mutex_lock(&pad_lock);
    int32_t result=checkLocked(handle);
    if(!result){
        const ControllerInfo v={.pixel_density=44.86f,.resolution_x=1920,.resolution_y=943,
                              .dead_zone_left=2,.dead_zone_right=2,.connected_count=1,.connected=1};
        if(!padWrite(out,&v,sizeof(v),_Alignof(ControllerInfo)))result=ERR_INVALID_ARG;
    }
    pthread_mutex_unlock(&pad_lock);
    return result;
}
static const RuntimeExport entries[]={
    {"scePadInit",initPad},{"scePadOpen",openPad},{"scePadClose",closePad},
    {"scePadReadState",readState},{"scePadRead",readPad},{"scePadGetControllerInformation",info},
    {"scePadResetLightBar",resetLight}
};
uintptr_t runtime_pad_resolve(const char *name) {
    const char *symbol=name?runtime_symbol(name):NULL;
    if(!symbol)return 0;
    for(size_t i=0;i<sizeof(entries)/sizeof(*entries);++i)
        if(!strcmp(symbol,entries[i].name))return (uintptr_t)entries[i].function;
    return 0;
}
void g3_pad_restore(void) { /* No device resources exist. */ }
void runtime_pad_report(void) {}
int runtime_pad_describe(void) {return 0;}

#ifdef G3_AIR_WIDE_PAD_FIXTURE
#include <assert.h>
static PadData state[2];
static ControllerInfo desc;
static bool writable=true;
int runtime_memory_write_backing(uintptr_t va,const void *src,uint64_t size) {
    if (!writable || !((va==(uintptr_t)state && size==sizeof(PadData)) ||
        (va==(uintptr_t)&desc && size==sizeof(ControllerInfo)))) return 0;
    memcpy((void *)va,src,size);
    return 1;
}
const char *runtime_symbol(const char *s) {return s;}
int main(void) {
    assert(openPad(1,0,0,0)==ERR_NOT_INITIALIZED && !initPad());
    assert(openPad(2,0,0,0)==ERR_INVALID_ARG && openPad(1,2,0,0)==PAD_HANDLE);
    assert(openPad(1,0,0,0)==ERR_ALREADY_OPENED);
    assert(readState(0,state)==ERR_INVALID_HANDLE && readState(1,NULL)==ERR_INVALID_ARG);
    assert(readState(1,(PadData *)((uintptr_t)state+1))==ERR_INVALID_ARG);
    assert(readState(1,(PadData *)(UINTPTR_MAX&~7ull))==ERR_INVALID_ARG);
    writable=false;
    assert(readState(1,state)==ERR_INVALID_ARG && !state[0].timestamp);
    writable=true;
    assert(readPad(1,state,65)==ERR_INVALID_ARG && readPad(1,state,64)==1);
    assert(!state[0].buttons && state[0].left_x==128 && state[0].orientation[3]==1 &&
           state[0].timestamp && state[0].connected && !state[1].timestamp);
    assert(!info(1,&desc) && desc.connected && desc.resolution_y==943);
    assert(!resetLight(1) && !closePad(1) && resetLight(1)==ERR_INVALID_HANDLE);
    assert(readState(1,state)==ERR_INVALID_HANDLE && openPad(1,0,0,0)==ERR_INVALID_ARG);
    assert(runtime_pad_resolve("scePadInit") && !runtime_pad_resolve("scePadSetVibration"));
}
#endif
