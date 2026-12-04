package com.example.urlshortener.service;

/** Carries an application failure that callers can translate into their own protocol. */
public final class UrlServiceException extends RuntimeException {
    private final Reason reason;

    public UrlServiceException(Reason reason) {
        this(reason, null);
    }

    public UrlServiceException(Reason reason, Throwable cause) {
        super(reason.name(), cause);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }

    public enum Reason {
        INVALID_DESTINATION,
        INVALID_EXPIRATION,
        LINK_NOT_FOUND,
        LINK_EXPIRED,
        CODE_ALLOCATION_EXHAUSTED,
        STORAGE_UNAVAILABLE
    }
}
