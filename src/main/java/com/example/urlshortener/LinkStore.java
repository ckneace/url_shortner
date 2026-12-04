package com.example.urlshortener;

import java.util.Optional;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

@Repository
class LinkStore {
    private final JdbcClient jdbc;

    LinkStore(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    boolean insert(String code, String destination) {
        return jdbc.sql("""
                INSERT INTO url_mappings (short_code, original_url)
                VALUES (?, ?)
                ON CONFLICT (short_code) DO NOTHING
                """).params(code, destination).update() == 1;
    }

    Optional<String> countAndGetDestination(String code) {
        return jdbc.sql("""
                UPDATE url_mappings
                SET click_count = click_count + 1
                WHERE short_code = ?
                RETURNING original_url
                """).param(code).query(String.class).optional();
    }

    Optional<Long> clickCount(String code) {
        return jdbc.sql("SELECT click_count FROM url_mappings WHERE short_code = ?")
                .param(code).query(Long.class).optional();
    }
}
