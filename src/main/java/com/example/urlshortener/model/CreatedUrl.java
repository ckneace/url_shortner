package com.example.urlshortener.model;

/** Identifies a newly stored link and its publicly usable short URL. */
public record CreatedUrl(String shortCode, String shortUrl, String originalUrl) {}
