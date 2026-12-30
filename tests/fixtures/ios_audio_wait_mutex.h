// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <pthread.h>
#include <time.h>
int pthread_mutex_timedlock(pthread_mutex_t *, const struct timespec *);
