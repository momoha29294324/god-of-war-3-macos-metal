// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "MobileLog.h"
#include "RenderDiagnostic.h"
#include <stdio.h>

typedef struct {
    const char *reason;
    char shader[768];
} G3MobileGameAlert;
// Write the same host-classified failure the app will present, immediately.
// Do not pass UIKit/NSError text or log again on Copy or Share.
static inline G3MobileGameAlert g3_mobile_log_game_alert(const char *missing,const char *error,bool recoverable,uint64_t depthReceipt) {
    G3MobileGameAlert alert={.reason=g3_mobile_known_stop(missing)};
    if (!strcmp(alert.reason,"unclassified")) alert.reason=g3_mobile_known_stop(error);
    if (!strcmp(alert.reason,"Metal 4 dual color pass"))
        g3_render_dual_report(alert.shader,sizeof(alert.shader));
    size_t used=strlen(alert.shader);
    g3_render_stop_report(alert.shader+used,sizeof(alert.shader)-used,
        !strcmp(alert.reason,"Metal 4 indexed triangles") ? depthReceipt : 0);
    // The shader reporter generates only allowlisted labels and numeric
    // identifiers. Preserve its newlines for UIKit but fold them for the
    // existing one-line sink, with enough room for all compiled stage fields.
    char line[1024];
    snprintf(line,sizeof(line),"game-alert stage=game-runtime reason=%s recoverable=%d%s%s",
             alert.reason,recoverable,alert.shader[0] ? " detail=" : "",alert.shader[0] ? alert.shader+1 : "");
    for (char *p=line;*p;++p) if (*p=='\n') *p=' ';
    g3_mobile_log_summary(line);
    g3_mobile_log_flush();
    return alert;
}
