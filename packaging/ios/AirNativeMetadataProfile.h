// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
#define G3_AIR_NATIVE_STOCK_SIGNAL 1
#endif
#if G3_AIR_NATIVE_43_STOCK_SIGNAL && !G3_AIR_NATIVE_43_AFTER_RECT
#error 4:3 signal must follow the independently observed native EOP
#endif
#if G3_AIR_NATIVE_REGISTERED_FLIP && !G3_AIR_NATIVE_STOCK_SIGNAL
#error native flip must follow a real stock EOP
#endif
#if G3_AIR_WIDE_1680_STOCK_SIGNAL && !G3_AIR_WIDE_1680_AFTER_RECT
#error proven stock signal must follow the 1680 first-rectangle observer
#endif
#if G3_AIR_NATIVE_43_AFTER_RECT && !G3_AIR_NATIVE_43_FIRST_DRAW
#error post-rectangle observation requires the separately proved 4:3 first-PM4 profile
#endif
#if G3_AIR_WIDE_1680_AFTER_RECT || G3_AIR_NATIVE_43_AFTER_RECT
#define G3_AIR_NATIVE_AFTER_RECT 1
#endif
#if G3_AIR_WIDE_1680_AFTER_RECT && (!G3_AIR_WIDE_1680_METADATA || !G3_AIR_WIDE_1680_FIRST_DRAW)
#error post-rectangle observation requires the distinct 1680 one-draw path
#endif
#if G3_AIR_WIDE_1680_FIRST_DRAW && !G3_AIR_WIDE_1680_METADATA
#error 1680 first draw must use the actual 1680 metadata profile
#endif
#if G3_AIR_NATIVE_43_FIRST_DRAW && !G3_AIR_NATIVE_43_METADATA
#error Vert+ first draw must use the actual 1280x960 metadata profile
#endif
#if G3_AIR_WIDE_1680_FIRST_DRAW || G3_AIR_NATIVE_43_FIRST_DRAW
#define G3_AIR_NATIVE_FIRST_DRAW 1
#endif
#if G3_AIR_WIDE_1680_METADATA && G3_AIR_NATIVE_43_METADATA
#error exactly one isolated native aspect may own the packet observer
#endif
#if G3_AIR_WIDE_1680_METADATA || G3_AIR_NATIVE_43_METADATA
#define G3_AIR_NATIVE_METADATA 1
#if G3_AIR_WIDE_1680_METADATA && G3_AIR_WIDE_WIDTH==1680 && G3_AIR_WIDE_HEIGHT==720
#define G3_AIR_NATIVE_SCOPE_BYTES 5505024u
#define G3_AIR_NATIVE_RECT_ROW 7168u
#define G3_AIR_NATIVE_RECT_PITCH 1792u
#define G3_AIR_NATIVE_RECT_TILES 1376256u
#define G3_AIR_NATIVE_RECT_DONE "Air 1680 exact first stock rectangle drained; no EOP or flip"
#define G3_AIR_NATIVE_TAG "air-1680"
#define G3_AIR_NATIVE_OBSERVED_DRAW "Air 1680 observed first stock draw; no dispatch"
#define G3_AIR_NATIVE_OBSERVED_COMPUTE "Air 1680 observed first stock dispatch; no dispatch"
#define G3_AIR_NATIVE_OBSERVED_EOP "Air 1680 EOP boundary; no write or ack"
#elif G3_AIR_NATIVE_43_METADATA && G3_AIR_WIDE_WIDTH==1280 && G3_AIR_WIDE_HEIGHT==960
#define G3_AIR_NATIVE_SCOPE_BYTES 4915200u
#define G3_AIR_NATIVE_RECT_ROW 5120u
#define G3_AIR_NATIVE_RECT_PITCH 1280u
#define G3_AIR_NATIVE_RECT_TILES 1228800u
#define G3_AIR_NATIVE_RECT_DONE "Air native4:3 exact first stock rectangle drained; no EOP or flip"
#define G3_AIR_NATIVE_TAG "air-native43"
#define G3_AIR_NATIVE_OBSERVED_DRAW "Air native4:3 observed first stock draw; no dispatch"
#define G3_AIR_NATIVE_OBSERVED_COMPUTE "Air native4:3 observed first stock dispatch; no dispatch"
#define G3_AIR_NATIVE_OBSERVED_EOP "Air native4:3 EOP boundary; no write or ack"
#else
#error metadata must match an observed native registration profile
#endif
#if !G3_AIR_WIDE_REGISTRATION || G3_AIR_WIDE_FIRST_RECT || (!G3_AIR_WIDE_1680_METADATA && G3_AIR_WIDE_1680_FIRST_DRAW)
#error isolated observers must not overlap another stock diagnostic
#endif
#endif
