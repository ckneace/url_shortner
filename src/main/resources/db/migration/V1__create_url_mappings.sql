CREATE TABLE url_mappings (
    short_code   TEXT COLLATE "C" PRIMARY KEY
                 CHECK (short_code ~ '^[0-9A-Za-z]{10}$'),
    original_url TEXT NOT NULL
                 CHECK (octet_length(original_url) BETWEEN 1 AND 2048),
    click_count  BIGINT NOT NULL DEFAULT 0
                 CHECK (click_count >= 0),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
