package com.example.urlshortener.repository;

import java.util.Optional;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** Stores mappings in PostgreSQL using prepared statements against the V1 schema. */
@Repository
public class JdbcUrlRepository implements UrlRepository {
    private final JdbcClient jdbc;

    public JdbcUrlRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public boolean insert(String shortCode, String originalUrl) {
        return jdbc.sql("""
                INSERT INTO url_mappings (short_code, original_url)
                VALUES (:code, :destination)
                ON CONFLICT (short_code) DO NOTHING
                """)
                .param("code", shortCode)
                .param("destination", originalUrl)
                .update() == 1;
    }

    @Override
    public Optional<String> incrementAndFindOriginalUrl(String shortCode) {
        return jdbc.sql("""
                UPDATE url_mappings
                SET click_count = click_count + 1
                WHERE short_code = :code
                RETURNING original_url
                """)
                .param("code", shortCode)
                .query(String.class)
                .optional();
    }

    @Override
    public Optional<Long> findClickCount(String shortCode) {
        return jdbc.sql("SELECT click_count FROM url_mappings WHERE short_code = :code")
                .param("code", shortCode)
                .query(Long.class)
                .optional();
    }
}
