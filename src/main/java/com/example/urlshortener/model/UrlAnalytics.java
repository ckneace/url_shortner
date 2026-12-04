package com.example.urlshortener.model;

/** Committed redirect count for an existing short code. */
public record UrlAnalytics(String shortCode, long clickCount) {}
