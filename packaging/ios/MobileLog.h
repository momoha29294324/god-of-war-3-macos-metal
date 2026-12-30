// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <TargetConditionals.h>
#include <stdbool.h>
#include "GnmStop.h"
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
// Log only fixed diagnostic text, states and numeric status codes, not
// guest messages, paths, NSError userInfo, inputs or raw GPU trace data.
bool g3_mobile_log_start(const char *documents);
bool g3_mobile_log_install_signals(void);
bool g3_mobile_log_capture_stdio(void);
void g3_mobile_log_flush(void);
// Best effort only, called for uncaught Objective-C exceptions, not from signals.
void g3_mobile_log_uncaught_objc(void);
// Public report fields are produced only from known host enums and shader IDs.
const char *g3_mobile_known_stop(const char *reason);
void g3_mobile_log_guest_stop(const char *reason);
// Only known host reasons become stable tokens; the supplied string is never logged.
void g3_mobile_log_gnm_stop(const G3GnmStop *stop,const char *reason,uint64_t replaySequence);
// Complete fixed-format host summary ONLY; never pass a stdio/guest line.
void g3_mobile_log_summary(const char *line);
void g3_mobile_log(const char *format, ...) __attribute__((format(printf,1,2)));
#endif
