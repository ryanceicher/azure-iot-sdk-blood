// Method expiry, MQTT pacing and HTTPS deadlines all require monotonic time.
#ifndef BIOT_CLOCK_H
#define BIOT_CLOCK_H

#include <stdint.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <time.h>
#endif

static inline uint64_t now_ns(void) {
#ifdef _WIN32
    return GetTickCount64() * 1000000ULL;
#else
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now))
        return 0;
    return (uint64_t)now.tv_sec * 1000000000 + (uint64_t)now.tv_nsec;
#endif
}

#endif
