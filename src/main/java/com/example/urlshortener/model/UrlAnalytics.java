package com.example.urlshortener.model;

/** The current redirect count for a short code. */
public record UrlAnalytics(String shortCode, long clickCount) {
}
