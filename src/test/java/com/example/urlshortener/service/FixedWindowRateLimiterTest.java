package com.example.urlshortener.service;

import java.time.Duration;

import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class FixedWindowRateLimiterTest {
    @Test
    void windowReportsTimeToRetryAndResetsAtBoundary() {
        var limiter = new FixedWindowRateLimiter(2, Duration.ofSeconds(60));
        assertThat(limiter.acquire(10)).isZero();
        assertThat(limiter.acquire(11)).isZero();
        assertThat(limiter.acquire(500_000_010)).isEqualTo(60);
        assertThat(limiter.acquire(59_500_000_010L)).isEqualTo(1);
        assertThat(limiter.acquire(60_000_000_010L)).isZero();
    }
}
