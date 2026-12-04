package com.example.urlshortener.repository;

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
    public boolean insert(String shortCode, String destination) {
        return execute(() -> jdbc.sql("""
                INSERT INTO url_mappings (short_code, original_url)
                VALUES (?, ?)
                ON CONFLICT (short_code) DO NOTHING
                """).params(shortCode, destination).update() == 1);
    }

    @Override
    public Optional<String> incrementClicksAndGetDestination(String shortCode) {
        // Updating and returning the destination in one statement prevents lost increments.
        return execute(() -> jdbc.sql("""
                UPDATE url_mappings
                SET click_count = click_count + 1
                WHERE short_code = ?
                RETURNING original_url
                """).param(shortCode).query(String.class).optional());
    }

    @Override
    public Optional<Long> findClickCount(String shortCode) {
        return execute(() -> jdbc.sql("SELECT click_count FROM url_mappings WHERE short_code = ?")
                .param(shortCode).query(Long.class).optional());
    }

    private static <T> T execute(Supplier<T> statement) {
        try {
            return statement.get();
        } catch (DataAccessException exception) {
            throw new UrlServiceException(STORAGE_UNAVAILABLE, exception);
        }
    }
}
