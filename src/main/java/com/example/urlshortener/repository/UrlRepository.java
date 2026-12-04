package com.example.urlshortener.repository;

import java.util.Optional;

/** Persistence operations for short URL mappings and counts. */
public interface UrlRepository {
    /** Inserts a mapping and returns false if the code already exists. */
    boolean insert(String shortCode, String originalUrl);

    /** Increments the count and returns the destination in one operation. */
    Optional<String> incrementAndFindOriginalUrl(String shortCode);

    /** Reads the current count without changing it. */
    Optional<Long> findClickCount(String shortCode);
}
