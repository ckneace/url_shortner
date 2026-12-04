package com.example.urlshortener.model;

import java.time.Instant;

import com.fasterxml.jackson.annotation.JsonInclude;

/** Identifies a newly stored link and its publicly usable short URL. */
public record CreatedUrl(String shortCode, String shortUrl, String originalUrl,
        @JsonInclude(JsonInclude.Include.NON_NULL) Instant expiresAt) {}
