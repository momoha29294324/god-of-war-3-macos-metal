// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

void g3_pad_set_vibration_percent(unsigned percent);
void g3_pad_stop_vibration(void);

typedef enum { G3RumbleOff, G3RumblePhone, G3RumbleController } G3RumbleTarget;
typedef struct {
    G3RumbleTarget target;
    float intensity, sharpness;
    uint64_t deadline;
} G3Rumble;

enum { G3RumbleFullStrength = 100 };

// Scale the mixed signal once. Changing the strength must preserve the two
// motors' balance and must not attenuate the signal again on pulse renewal.
static inline G3Rumble g3RumbleAtStrength(G3Rumble request, unsigned percent) {
    if (!percent) return (G3Rumble){0};
    if (percent < G3RumbleFullStrength) request.intensity *= (float)percent / G3RumbleFullStrength;
    return request;
}

// The connected pad owns rumble even when it has no actuator. Match the
// desktop pad's one-second safety limit, extended by each new motor report.
static inline G3Rumble g3RumbleRequest(uint8_t large, uint8_t small, uint64_t sent,
                                      bool connected, bool padHaptics, bool phoneHaptics) {
    unsigned power = large > small ? large : small;
    if (!power || !(connected ? padHaptics : phoneHaptics)) return (G3Rumble){0};
    return (G3Rumble){connected ? G3RumbleController : G3RumblePhone,
                      power / 255.f, (float)small / power, sent + UINT64_C(1000000000)};
}

static inline double g3RumbleRemaining(G3Rumble request, uint64_t now) {
    return request.deadline > now ? (request.deadline - now) / 1e9 : 0;
}
