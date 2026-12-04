package com.example.urlshortener.model;

/** JSON model for the API's error envelope. */
public record ApiErrorResponse(Detail error) {
    /** Provides a stable error code, a caller-facing message, and the request ID. */
    public record Detail(String code, String message, String requestId) {}
}
