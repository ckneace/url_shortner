package com.example.urlshortener.repository;

import java.time.Instant;
import java.util.Optional;

/** Persistence operations required by the short-link use cases. */
public interface UrlRepository {
    /** Returns false when the short code is already assigned. */
    boolean insert(String shortCode, String destination, Instant expiresAt);

    /** Atomically increments the counter and returns the destination for an active link. */
    Optional<String> incrementClicksAndGetDestination(String shortCode);

    boolean isExpired(String shortCode);

    Optional<Long> findClickCount(String shortCode);
}
