#define ALLOC_MAX 8
enum { ALLOC_SHARE = 64 };   // submissions one allocator serves before the next takes another (see g_alloc_fence)
// The most submissions mtl_sub_begin lets stand uncompleted: ALLOC_MAX allocators of ALLOC_SHARE submissions each. It sizes what is held per submission in flight (POST_RING, VIS_RING)
enum { SUB_FLIGHT_MAX = ALLOC_MAX * ALLOC_SHARE };
