// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

typedef enum {
    G3ShadowBoost, G3Gamma, G3Contrast, G3Saturation, G3ColorCount
} G3ColorOption;

typedef struct { unsigned value[G3ColorCount]; } G3DisplaySettings;

// The mobile menus and Mac launch overrides share the same discrete values.
static const struct { const char *key; unsigned min, max, step, initial; } g3ColorOptions[G3ColorCount]={
    [G3ShadowBoost]={"G3_SHADOW_BOOST",0,3,1,1},
    [G3Gamma]={"G3_GAMMA_PERCENT",70,130,5,100},
    [G3Contrast]={"G3_CONTRAST_PERCENT",70,130,5,100},
    [G3Saturation]={"G3_SATURATION_PERCENT",0,150,10,100}
};

static inline bool g3ValidColor(unsigned i,unsigned value) {
    return value>=g3ColorOptions[i].min && value<=g3ColorOptions[i].max &&
           (value-g3ColorOptions[i].min)%g3ColorOptions[i].step==0;
}

static inline unsigned g3LaunchColor(unsigned i) {
    const char *s=getenv(g3ColorOptions[i].key);
    if (s && *s && strlen(s)<=3 && strspn(s,"0123456789")==strlen(s)) {
        unsigned value=(unsigned)strtoul(s,NULL,10);
        if (g3ValidColor(i,value)) return value;
    }
    return g3ColorOptions[i].initial;
}

static inline G3DisplaySettings g3DisplayDefaults(void) {
    G3DisplaySettings settings;
    for (unsigned i=0;i<G3ColorCount;++i) settings.value[i]=g3LaunchColor(i);
    return settings;
}


// One float4 in the host Metal library. Fixed diagnostics still consume
// just the first float with the external library's original gamma kernel.
typedef struct {
    float gamma, boost, contrast, saturation;
} G3VideoColor;

static inline G3VideoColor g3VideoColor(float gamma,const G3DisplaySettings *settings) {
    if (!settings) return (G3VideoColor){gamma,0,1,1};
    const unsigned *c=settings->value;
    return (G3VideoColor){gamma*(100.f/c[G3Gamma]),.8f*c[G3ShadowBoost],
                          c[G3Contrast]/100.f,c[G3Saturation]/100.f};
}
