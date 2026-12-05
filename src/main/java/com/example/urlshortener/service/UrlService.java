package com.example.urlshortener.service;

import java.net.URI;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;

import com.example.urlshortener.model.CreateUrlRequest;
import com.example.urlshortener.model.CreatedUrl;
import com.example.urlshortener.model.UrlAnalytics;
import com.example.urlshortener.repository.UrlRepository;

import static com.example.urlshortener.service.UrlServiceException.Reason.CODE_ALLOCATION_EXHAUSTED;
import static com.example.urlshortener.service.UrlServiceException.Reason.INVALID_EXPIRATION;
import static com.example.urlshortener.service.UrlServiceException.Reason.LINK_EXPIRED;
import static com.example.urlshortener.service.UrlServiceException.Reason.LINK_NOT_FOUND;

/** Coordinates link creation, counted redirects, and analytics reads. */
public final class UrlService {
    private static final int MAX_CREATION_ATTEMPTS = 5;
    private static final Instant LATEST_EXPIRATION = Instant.parse("9999-12-31T23:59:59.999999Z");

    private final UrlRepository repository;
    private final ShortCodeGenerator codeGenerator;
    private final String publicOrigin;

    public UrlService(UrlRepository repository, ShortCodeGenerator codeGenerator, String publicOrigin) {
        this.repository = repository;
        this.codeGenerator = codeGenerator;
        this.publicOrigin = UrlValidator.publicOrigin(publicOrigin);
    }

    public CreatedUrl create(CreateUrlRequest request) {
        String destination = UrlValidator.destination(request.url());
        Instant expiresAt = parseExpiration(request.expiresAt());
        for (int attempt = 0; attempt < MAX_CREATION_ATTEMPTS; attempt++) {
            String code = codeGenerator.generate();
            if (repository.insert(code, destination, expiresAt)) {
                return new CreatedUrl(code, publicOrigin + "/" + code, destination, expiresAt);
            }
        }
        throw new UrlServiceException(CODE_ALLOCATION_EXHAUSTED);
    }

    public URI recordRedirect(String code) {
        var destination = repository.incrementClicksAndGetDestination(code);
        if (destination.isEmpty()) {
            var reason = repository.isExpired(code) ? LINK_EXPIRED : LINK_NOT_FOUND;
            throw new UrlServiceException(reason);
        }
        return URI.create(destination.get());
    }

    public UrlAnalytics getAnalytics(String code) {
        long count = repository.findClickCount(code)
                .orElseThrow(() -> new UrlServiceException(LINK_NOT_FOUND));
        return new UrlAnalytics(code, count);
    }

    private static Instant parseExpiration(String input) {
        if (input == null) {
            return null;
        }
        Instant expiresAt;
        try {
            // PostgreSQL stores microseconds. Validate and return the exact precision we persist.
            expiresAt = OffsetDateTime.parse(input).toInstant().truncatedTo(ChronoUnit.MICROS);
        } catch (DateTimeParseException ignored) {
            throw new UrlServiceException(INVALID_EXPIRATION);
        }
        if (!expiresAt.isAfter(Instant.now()) || expiresAt.isAfter(LATEST_EXPIRATION)) {
            throw new UrlServiceException(INVALID_EXPIRATION);
        }
        return expiresAt;
    }
}
