package com.example.urlshortener.model;

/** JSON envelope shared by API error responses. */
public record ApiErrorResponse(ErrorDetail error) {
    /** Contains client-safe error information and its response correlation ID. */
    public record ErrorDetail(String code, String message, String requestId) {
    }
}
