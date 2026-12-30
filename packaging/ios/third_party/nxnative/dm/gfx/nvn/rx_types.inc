enum { RX_PEND_MAX = 48 };
enum { REC_CMT_NOW = 0, REC_CMT_END = 1, REC_CMT_SEG = 2 };   // RO_COMMIT a[5]: commit now (mdi_wait / copy cut / busy=0), submission end (DM_NVN_SUB_MERGE), or segment cut (held while rx_inflight >= cut_busy_limit)
static id g_rx_held_cb[RX_PEND_MAX]; static DmCommitFB *g_rx_fb[RX_PEND_MAX]; static id g_rx_stamp_heap[RX_PEND_MAX]; static int g_rx_stamp[RX_PEND_MAX], g_rx_npend;   // the held submissions, oldest first; stamp: the heap slot of the boundary after it (-1: none)
static int g_rx_after, g_rx_want_stamp;   // the last record was a held submission-end commit (or its signal or note); the next boundary stamp is the last held CB's end
static uint64_t g_rx_ubc;   // the newest uniform shadow the held submissions read (ubc_wait at the commit)
static id<MTLSharedEvent> g_rx_ev; static _Atomic uint64_t g_rx_seq, g_rx_need_fence, g_rx_queued;   // signalled with ++g_rx_seq after every commit on g_q4 (rx_mark_locked); highest fence a blocking waiter needs committed (rec_wake_for_fence); RO_COMMIT buffers queued on the encode thread and not yet committed to g_q4
static uint64_t g_rx_merged, g_rx_cbs; static int g_rx_last_nb;   // submissions / segments held and committed with a later one; commit calls of main command buffers; command buffers in the last one
