package com.example.urlshortener.model;

/** Supplies a destination and an optional offset timestamp for a new short link. */
public record CreateUrlRequest(String url, String expiresAt) {}
