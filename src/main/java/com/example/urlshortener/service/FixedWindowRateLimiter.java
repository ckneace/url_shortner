package com.example.urlshortener.service;

import java.time.Duration;

/** Tracks the shared demo quota in one fixed window using monotonic time. */
public final class FixedWindowRateLimiter {
    private static final long NANOS_PER_SECOND = Duration.ofSeconds(1).toNanos();
    private final int limit;
    private final long windowNanos;
    private boolean started;
    private long windowStart;
    private int used;

    public FixedWindowRateLimiter(int limit, Duration duration) {
        this.limit = limit;
        this.windowNanos = duration.toNanos();
    }

    /** Returns zero when admitted, or the remaining wait rounded up to whole seconds. */
    public synchronized long acquire(long now) {
        if (!started || now - windowStart >= windowNanos) {
            started = true;
            windowStart = now;
            used = 0;
        }
        if (used < limit) {
            used++;
            return 0;
        }
        long remaining = windowNanos - (now - windowStart);
        return (remaining - 1) / NANOS_PER_SECOND + 1;
    }
}
