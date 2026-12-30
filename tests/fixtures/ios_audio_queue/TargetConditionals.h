#pragma once
#if defined(G3_TEST_MAC_AUDIO)
#include_next <TargetConditionals.h>
#else
#undef TARGET_OS_IOS
#define TARGET_OS_IOS 1
#endif
