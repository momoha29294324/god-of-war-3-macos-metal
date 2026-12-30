// SPDX-License-Identifier: GPL-2.0-or-later
#include "MobileLog.h"
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum { SUMMARY_LIMIT=1023, FATAL_LINE=64 };
static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
static int folder=-1, logfd=-1;
// Darwin public stdio streams. Install once from main before UIKit starts.
// fd 1/2 remain untouched.
typedef struct {
    char partial[768];
    unsigned used;
    bool overflow;
    const char *name;
} G3MobileStream;
static G3MobileStream output={.name="stdout"}, errors={.name="stderr"};
static FILE *captured_stdout,*captured_stderr;
static unsigned categoryCounts[12];

// Only write a fixed line in signal context. Keep this descriptor open for
// the lifetime of the process, even when the normal logger fails.
static int fatalFD=-1;
static atomic_flag fatalWritten=ATOMIC_FLAG_INIT;
static const struct { int number; size_t length; char line[FATAL_LINE]; } fatalSignals[]={
#define G3_FATAL(sig) {sig,sizeof("\nfatal-signal " #sig "\n")-1,"\nfatal-signal " #sig "\n"}
    G3_FATAL(SIGABRT), G3_FATAL(SIGSEGV), G3_FATAL(SIGBUS),
    G3_FATAL(SIGILL), G3_FATAL(SIGFPE), G3_FATAL(SIGTRAP)
#undef G3_FATAL
};

static void fatalSignal(int sig,siginfo_t *info,void *context) {
    (void)context;
    struct sigaction reset={.sa_handler=SIG_DFL};
    sigaction(sig,&reset,NULL);
    if (!atomic_flag_test_and_set(&fatalWritten)) {
        for (unsigned i=0;i<sizeof(fatalSignals)/sizeof(*fatalSignals);++i) {
            if (sig!=fatalSignals[i].number) continue;
            (void)write(fatalFD,fatalSignals[i].line,fatalSignals[i].length);
            break;
        }
    }
    // Synchronous faults repeat at the original instruction. A software
    // signal must be delivered again on this thread with default handling.
    if (sig==SIGABRT || info->si_code==SI_USER || !info->si_code) raise(sig);
}

// Documents is user-editable. Only import known tokens, never raw prior
// console text. The share sheet exports the new log after a restart.
static void notePreviousSignal(void) {
    int fd=openat(folder,"log.prev.txt",O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return;
    struct stat st;
    char tail[4097];
    ssize_t n=0;
    if (!fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_nlink==1)
        n=pread(fd,tail,sizeof(tail)-1,st.st_size>4096 ? st.st_size-4096 : 0);
    close(fd);
    if (n<=0) return;
    tail[n]=0;
    for (unsigned i=0;i<sizeof(fatalSignals)/sizeof(*fatalSignals);++i) {
        const char *line=fatalSignals[i].line;
        if (strstr(tail,line)) {
            g3_mobile_log("previous-%.*s see-log.prev.txt",(int)strlen(line)-2,line+1);
            break;
        }
    }
}

// Called once during startup. Never replace another component's handler.
bool g3_mobile_log_install_signals(void) {
    if (logfd<0 || fatalFD>=0) return false;
    notePreviousSignal();
    fatalFD=fcntl(logfd,F_DUPFD_CLOEXEC,3);
    if (fatalFD<0) return false;
    struct sigaction action={.sa_sigaction=fatalSignal,.sa_flags=SA_SIGINFO|SA_ONSTACK};
    bool ok=true;
    for (unsigned i=0;i<sizeof(fatalSignals)/sizeof(*fatalSignals);++i) {
        const int sig=fatalSignals[i].number;
        struct sigaction prior;
        if (sigaction(sig,NULL,&prior) || prior.sa_handler!=SIG_DFL || sigaction(sig,&action,NULL)) ok=false;
    }
    return ok;
}

// Only a new process advances log.prev.txt. Keep the same append target
// through pauses, long diagnostic sessions and fatal signal delivery.
static bool openLaunchLog(void) {
    struct stat st;
    if (fstatat(folder,"log.txt",&st,AT_SYMLINK_NOFOLLOW)==0) {
        if (!S_ISREG(st.st_mode) || st.st_nlink!=1) return false;
        if (renameat(folder,"log.txt",folder,"log.prev.txt")) return false;
    } else if (errno!=ENOENT) return false;
    logfd=openat(folder,"log.txt",O_WRONLY|O_APPEND|O_CREAT|O_EXCL|O_CLOEXEC|O_NOFOLLOW,0600);
    return logfd>=0;
}

bool g3_mobile_log_start(const char *documents) {
    pthread_mutex_lock(&lock);
    if (folder<0 && documents) {
        folder=open(documents,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
        if (folder>=0 && !openLaunchLog()) { close(folder); folder=-1; }
    }
    bool ok=logfd>=0;
    pthread_mutex_unlock(&lock);
    return ok;
}

static void writeMessage(const char *message) {
    char line[SUMMARY_LIMIT+40];
    time_t wall=time(NULL);
    struct tm utc;
    if (!gmtime_r(&wall,&utc)) return;
    char date[32];
    if (!strftime(date,sizeof(date),"%Y-%m-%dT%H:%M:%SZ",&utc)) return;
    int n=snprintf(line,sizeof(line),"%s %s\n",date,message);
    if (n<=0 || (size_t)n>=sizeof(line)) return;
    if (logfd>=0) {
        size_t sent=0;
        while (sent<(size_t)n) {
            ssize_t r=write(logfd,line+sent,(size_t)n-sent);
            if (r<0 && errno==EINTR) continue;
            if (r<=0) break;
            sent+=(size_t)r;
        }
    }
}

void g3_mobile_log_summary(const char *line) {
    size_t n=strnlen(line,SUMMARY_LIMIT+1);
    if (n>SUMMARY_LIMIT) return;
    // The only callers build fixed-format summaries and known labels.
    for (size_t i=0;i<n;i++)
        if ((unsigned char)line[i]<32 || line[i]==127) return;
    pthread_mutex_lock(&lock);
    writeMessage(line);
    pthread_mutex_unlock(&lock);
}

void g3_mobile_log_uncaught_objc(void) {
    // Avoid deadlocking if the failure interrupted logging itself. Do not
    // touch stdio buffers, exception objects or the native crash reporter.
    if (pthread_mutex_trylock(&lock)!=0) return;
    writeMessage("fatal-objc-uncaught see-system-crash-report");
    pthread_mutex_unlock(&lock);
}

void g3_mobile_log(const char *format,...) {
    char message[400];
    va_list args;
    va_start(args,format);
    vsnprintf(message,sizeof(message),format,args);
    va_end(args);
    for (char *p=message;*p;++p) if ((unsigned char)*p<32 || *p==127) *p=' ';
    pthread_mutex_lock(&lock);
    writeMessage(message);
    pthread_mutex_unlock(&lock);
}

// The upstream console is plain stderr. GOW3's stdout carries VideoOut and
// runtime state too, but either stream can contain guest/user paths or
// arbitrary text. Reconstruct only known, useful numeric host records.
// New textual categories must be exact labels, never raw suffixes.
const char *g3_mobile_known_stop(const char *s) {
    static const char *const labels[]={
        "GNM WAIT_REG_MEM","GNM DMA_DATA","GNM DRAW_INDEX_2","GNM DRAW_INDEX_AUTO",
        "GNM EVENT_WRITE","GNM EVENT_WRITE_EOP","GNM EVENT_WRITE_EOS","GNM SET_PREDICATION",
        "GNM ZPASS_DONE","GNM DISPATCH_DIRECT","GNM register range","GNM malformed packet",
        "GNM opcode","GNM depth target","GNM color mask","GNM indexed state","GNM index range",
        "GNM render state","GNM vertex buffer","GNM texture allocation","GNM texture format",
        "GNM post-processing","GNM RG16F reduction","GNM multiple render targets",
        "Metal 4 render pass completion","Metal 4 memory wait","Metal 4 indexed triangles","Metal 4 depth clear",
        "Metal 4 ambient light","Metal 4 volume lighting","Metal 4 image transfer",
        "Metal 4 depth barrier","Metal depth barrier","Metal 4 draw failed","Metal 4 completion failed",
        "Metal 4 depth and stencil","Metal 4 dual color pass","Metal 4 fullscreen pass",
        "Metal 4 rectangle","Metal 4 depth downsample","Metal 4 depth prepass",
        "Metal 4 post-processing","Metal 4 textured triangle","Metal 4 compute pair boundary",
        "Metal 4 delegated output completion","Metal 4 output successor mismatch",
        "Metal 4 missing output successor","Metal 4 submission completion",
        "Runtime already started","Guest data path too long","Unable to mount romfs.img",
        "Unable to read SHELL.WAD through /app0","Unknown import","Unresolved import",
        "End of bounded run","Preview complete","Metal 4 scanout failed","Metal 4 scanout copy failed",
        "Metal 4 queue feedback error","Metal 4 presentation failed","Metal 4 VideoOut allocation failed",
        "Metal 4 VideoOut ring texture allocation failed","Metal 4 VideoOut ring allocator allocation failed",
        "Missing VideoOut buffer attributes","VideoOut format or memory unavailable","Missing compiled entry point",
        "Guest requested exit during initialization","Guest exited during startup","Unsupported guest exception unwinding",
        "Unable to recycle guest memory","Insufficient space for the game memory pool",
        "Insufficient virtual address space for the game memory pool","GNM completion writeback",
        "GNM constant commands","GNM memory allocation","Metal 4 GPU failure",
        NULL
    };
    if (s) for (unsigned i=0;labels[i];++i) if (!strcmp(s,labels[i])) return labels[i];
    return "unclassified";
}

void g3_mobile_log_gnm_stop(const G3GnmStop *stop,const char *reason,uint64_t replaySequence) {
    const char *code="UNKNOWN", *site="unknown";
    static const struct { const char *label, *code; } known[]={
#define G3_GNM_REASON(id, label) {label,#id},
#include "GnmStopReasons.inc"
#undef G3_GNM_REASON
    };
    if (reason) for (unsigned i=0;i<sizeof(known)/sizeof(*known);++i)
        if (!strcmp(reason,known[i].label)) { code=known[i].code; break; }
    if (stop) switch (stop->site) {
        case G3_GNM_WALK: site="walk"; break;
        case G3_GNM_PACKET: site="packet"; break;
        case G3_GNM_QUERY_FINALIZE: site="query-finalize"; break;
        case G3_GNM_SUBMIT: site="submit"; break;
        case G3_GNM_WRITEBACK: site="writeback"; break;
        default: break;
    }
    if (stop && (stop->site==G3_GNM_WALK || stop->site==G3_GNM_PACKET) &&
        stop->hasPacket && stop->depth<=G3_GNM_MAX_IB_DEPTH) {
        if (stop->opcode>=0 && stop->opcode<=255)
            g3_mobile_log("gnm-stop site=%s code=%s job=%llu ibDepth=%u packetWord=%u opcode=0x%02x",
                          site,code,(unsigned long long)replaySequence,stop->depth,stop->packetWord,
                          (unsigned)stop->opcode);
        else
            g3_mobile_log("gnm-stop site=%s code=%s job=%llu ibDepth=%u packetWord=%u",
                          site,code,(unsigned long long)replaySequence,stop->depth,stop->packetWord);
    } else if (replaySequence)
        g3_mobile_log("gnm-stop site=%s code=%s job=%llu",
                      site,code,(unsigned long long)replaySequence);
    else
        g3_mobile_log("gnm-stop site=%s code=%s",site,code);
    g3_mobile_log_flush();
}

void g3_mobile_log_guest_stop(const char *reason) {
    unsigned code;
    if (reason && sscanf(reason,"Guest exception 0x%8x",&code)==1)
        g3_mobile_log("guest-stop exception=%#x",code);
    else
        g3_mobile_log("guest-stop reason=%s",g3_mobile_known_stop(reason));
}

static void emitCaptured(G3MobileStream *s) {
    if (!s->used || s->overflow) return;
    s->partial[s->used]=0;
    const char *line=s->partial;
    char message[300], value[222];
    unsigned a,b,c,d,e,f;
    unsigned long long address,count,bindings;
    int status, slot;
    long long arg;
    unsigned category;
    const char *stop="GNM worker stopped: ";
    const char *unsupported="STOP: first unsupported PS4 import: ";
    const char *index=strrchr(line,'(');
    if (!strncmp(line,stop,strlen(stop))) {
        category=0;
        snprintf(value,sizeof(value),"gnm-worker-stop reason=%s",g3_mobile_known_stop(line+strlen(stop)));
    } else if (sscanf(line,"GNM timeout at 0x%16llx cmd=%8x value=%8x mask=%8x ref=%8x",&address,&a,&b,&c,&d)==5) {
        category=1;
        // Register/label address and current raw guest value are not needed.
        snprintf(value,sizeof(value),"gnm-wait-timeout command=%#x mask=%#x",a,c);
    } else if (sscanf(line,"GNM: unsupported opcode %8x at %9u",&a,&b)==2) {
        category=2;
        snprintf(value,sizeof(value),"gnm-unsupported opcode=%#x packetOffset=%u",a,b);
    } else if (sscanf(line,"iOS VideoOut: %9u render targets %9ux%9u, pitch %9u, format 0x%8x, tiling %9u",&a,&b,&c,&d,&e,&f)==6) {
        category=3;
        snprintf(value,sizeof(value),"video-out targets=%u width=%u height=%u pitch=%u format=%#x tiling=%u",a,b,c,d,e,f);
    } else if (sscanf(line,"VideoOut flip %19llu: slot %9d arg=%18lld",&count,&slot,&arg)==3 && count<=3) {
        category=4;
        snprintf(value,sizeof(value),"video-out-first-flip count=%llu slot=%d",count,slot);
    } else if (sscanf(line,"Runtime: guest requested exit(%9d)",&status)==1 ||
               sscanf(line,"Runtime: guest requested _exit(%9d)",&status)==1) {
        category=5;
        snprintf(value,sizeof(value),"guest-exit status=%d",status);
    } else if (sscanf(line,"STOP: guest raised debug exception code=0x%8x",&a)==1) {
        category=6;
        snprintf(value,sizeof(value),"guest-debug-exception code=%#x",a);
    } else if (sscanf(line,"Runtime: flexible map of %19llu bytes failed (0x%8x), in use=%19llu",&count,&a,&address)==3) {
        category=7;
        snprintf(value,sizeof(value),"guest-memory-map-failed bytes=%llu status=%#x used=%llu",count,a,address);
    } else if (sscanf(line,"GNM invalid command array count=%9u",&a)==1) {
        category=8;
        snprintf(value,sizeof(value),"gnm-invalid-command-count count=%u",a);
    } else if (sscanf(line,"GNM rejected buffer %9u/%9u addr=0x%16llx bytes=%9u",&a,&b,&address,&c)==4) {
        category=9;
        snprintf(value,sizeof(value),"gnm-rejected-buffer index=%u of=%u bytes=%u",a,b,c);
    } else if (!strncmp(line,unsupported,strlen(unsupported)) && index && sscanf(index,"(index %9u)",&a)==1) {
        category=10;
        snprintf(value,sizeof(value),"guest-unresolved-import slot=%u",a);
    } else if (sscanf(line,"Starting linked module %19llu at image offset 0x%16llx; native bindings=%19llu",
                      &count,&address,&bindings)==3) {
        category=11;
        snprintf(value,sizeof(value),"guest-module-start module=%llu nativeBindings=%llu",count,bindings);
    } else {
        // Arbitrary guest printf, file/URL paths, error objects and detailed
        // debug/per-frame output must never become persisted user logs.
        return;
    }
    unsigned cap=(category==3 || category==4) ? 4 : 16;
    if (categoryCounts[category]>=cap) return;
    ++categoryCounts[category];
    snprintf(message,sizeof(message),"%s %s",s->name,value);
    writeMessage(message);
}

static int route(void *cookie,const char *data,int count) {
    G3MobileStream *s=cookie;
    pthread_mutex_lock(&lock);
    for (int i=0;i<count;++i) {
        unsigned char c=(unsigned char)data[i];
        if (c=='\n') {
            emitCaptured(s);
            s->used=0;
            s->overflow=false;
        } else if (c<32 || c>=127 || s->used==sizeof(s->partial)-1) {
            // Reject, not truncate, to avoid accepting a spoofed prefix.
            s->overflow=true;
        } else if (!s->overflow) s->partial[s->used++]=(char)c;
    }
    pthread_mutex_unlock(&lock);
    return count;
}

bool g3_mobile_log_capture_stdio(void) {
    if (captured_stdout && captured_stderr) return true;
    if (logfd<0) return false;
    FILE *out=funopen(&output,NULL,route,NULL,NULL);
    FILE *err=funopen(&errors,NULL,route,NULL,NULL);
    if (!out || !err) { if (out) fclose(out); if (err) fclose(err); return false; }
    if (setvbuf(out,NULL,_IOLBF,0) || setvbuf(err,NULL,_IOLBF,0)) {
        fclose(out); fclose(err); return false;
    }
    (void)fflush(stdout);
    (void)fflush(stderr);
    stdout=captured_stdout=out;
    stderr=captured_stderr=err;
    return true;
}

void g3_mobile_log_flush(void) {
    if (captured_stdout) (void)fflush(captured_stdout);
    if (captured_stderr) (void)fflush(captured_stderr);
    pthread_mutex_lock(&lock);
    emitCaptured(&output);
    emitCaptured(&errors);
    output.used=errors.used=0;
    output.overflow=errors.overflow=false;
    pthread_mutex_unlock(&lock);
}
#endif
