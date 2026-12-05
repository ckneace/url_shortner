package com.example.urlshortener.repository;

import java.sql.Types;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Optional;
import java.util.function.Supplier;

import com.example.urlshortener.service.UrlServiceException;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import static com.example.urlshortener.service.UrlServiceException.Reason.STORAGE_UNAVAILABLE;

/** Persists URL mappings and click counts using parameterized PostgreSQL statements. */
@Repository
class JdbcUrlRepository implements UrlRepository {
    private final JdbcClient jdbc;

    JdbcUrlRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public boolean insert(String shortCode, String destination, Instant expiresAt) {
        var timestamp = expiresAt == null ? null : expiresAt.atOffset(ZoneOffset.UTC);
        return withStorageErrorHandling(() -> jdbc.sql("""
                INSERT INTO url_mappings (short_code, original_url, expires_at)
                VALUES (:shortCode, :destination, :expiresAt)
                ON CONFLICT (short_code) DO NOTHING
                """)
                .param("shortCode", shortCode)
                .param("destination", destination)
                .param("expiresAt", timestamp, Types.TIMESTAMP_WITH_TIMEZONE)
                .update() == 1);
    }

    @Override
    public Optional<String> incrementClicksAndGetDestination(String shortCode) {
        // The expiration decision and increment share the same database statement.
        return withStorageErrorHandling(() -> jdbc.sql("""
                UPDATE url_mappings
                SET click_count = click_count + 1
                WHERE short_code = ?
                  AND (expires_at IS NULL OR expires_at > statement_timestamp())
                RETURNING original_url
                """)
                .param(shortCode)
                .query(String.class)
                .optional());
    }

    @Override
    public boolean isExpired(String shortCode) {
        return withStorageErrorHandling(() -> jdbc.sql("""
                SELECT EXISTS (
                    SELECT 1 FROM url_mappings
                    WHERE short_code = ? AND expires_at <= statement_timestamp()
                )
                """)
                .param(shortCode)
                .query(Boolean.class)
                .single());
    }

    @Override
    public Optional<Long> findClickCount(String shortCode) {
        return withStorageErrorHandling(() -> jdbc.sql("SELECT click_count FROM url_mappings WHERE short_code = ?")
                .param(shortCode)
                .query(Long.class)
                .optional());
    }

    private static <T> T withStorageErrorHandling(Supplier<T> operation) {
        try {
            return operation.get();
        } catch (DataAccessException exception) {
            throw new UrlServiceException(STORAGE_UNAVAILABLE, exception);
        }
    }
}
