typedef struct { CFTypeRef o; int add; } res_op;
static os_unfair_lock g_res_commit_mu = OS_UNFAIR_LOCK_INIT;   // taken before g_res_mu, never inside it
