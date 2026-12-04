package com.example.urlshortener.model;

/** The code, public short URL, and stored destination of a newly created link. */
public record CreatedUrl(String shortCode, String shortUrl, String originalUrl) {
}
