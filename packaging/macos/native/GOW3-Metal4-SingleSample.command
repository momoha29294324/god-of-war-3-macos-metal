#!/bin/zsh
# SPDX-License-Identifier: GPL-2.0-or-later
# Keep this optional launcher next to the local Mac test app. These overrides
# apply only to its child process. The signed app and its defaults stay intact.
set -eu
launcher="${0:A:h}/GOW3-Metal4.app/Contents/MacOS/GOW3Launcher"
if [[ ! -x "$launcher" ]]; then
    print -u2 "请把本文件和 GOW3-Metal4.app 放在同一目录中。"
    exit 1
fi
export GOW3_NO_MSAA=1
export DM_NVN_CUT_BUSY=2
exec "$launcher"
