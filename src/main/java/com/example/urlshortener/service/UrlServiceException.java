package com.example.urlshortener.service;

/** Identifies a use-case failure without carrying destination or storage details. */
public final class UrlServiceException extends RuntimeException {
    /** Failure reasons exposed by the URL use cases. */
    public enum Reason {
        INVALID_DESTINATION,
        SHORT_URL_NOT_FOUND,
        CODE_ALLOCATION_EXHAUSTED
    }

    private final Reason reason;

    public UrlServiceException(Reason reason) {
        super(reason.name());
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
