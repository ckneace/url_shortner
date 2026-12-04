package com.example.urlshortener.repository;

import java.util.Optional;

/** Persistence operations required by the short-link use cases. */
public interface UrlRepository {
    /** Returns false when the short code is already assigned. */
    boolean insert(String shortCode, String destination);

    /** Atomically increments the counter and returns the destination, if the code exists. */
    Optional<String> incrementClicksAndGetDestination(String shortCode);

    Optional<Long> findClickCount(String shortCode);
}
