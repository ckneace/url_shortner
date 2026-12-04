package com.example.urlshortener.controller;

import com.example.urlshortener.model.ApiErrorResponse;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpStatus;

/** Describes a safe client-facing HTTP error and its JSON representation. */
final class ApiProblem extends RuntimeException {
    private final HttpStatus status;
    private final String code;

    ApiProblem(HttpStatus status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }

    HttpStatus status() {
        return status;
    }

    static ApiProblem notFound() {
        return new ApiProblem(HttpStatus.NOT_FOUND, "SHORT_URL_NOT_FOUND", "Short link not found");
    }

    static ApiProblem invalidExpiration() {
        return new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_EXPIRATION",
                "expiresAt must be a future ISO 8601 timestamp with a time-zone offset");
    }

    ApiErrorResponse envelope(HttpServletRequest request) {
        var detail = new ApiErrorResponse.Detail(code, getMessage(), RequestLoggingFilter.requestId(request));
        return new ApiErrorResponse(detail);
    }
}
