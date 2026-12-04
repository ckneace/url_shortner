package com.example.urlshortener.service;

import java.net.URI;

import com.example.urlshortener.model.CreatedUrl;
import com.example.urlshortener.model.UrlAnalytics;
import com.example.urlshortener.repository.UrlRepository;

import static com.example.urlshortener.service.UrlServiceException.Reason.CODE_ALLOCATION_EXHAUSTED;
import static com.example.urlshortener.service.UrlServiceException.Reason.LINK_NOT_FOUND;

/** Coordinates link creation, counted redirects, and analytics reads. */
public final class UrlService {
    private static final int MAX_CREATION_ATTEMPTS = 5;

    private final UrlRepository repository;
    private final ShortCodeGenerator codeGenerator;
    private final String publicOrigin;

    public UrlService(UrlRepository repository, ShortCodeGenerator codeGenerator, String publicOrigin) {
        this.repository = repository;
        this.codeGenerator = codeGenerator;
        this.publicOrigin = UrlValidator.publicOrigin(publicOrigin);
    }

    public CreatedUrl create(String url) {
        String destination = UrlValidator.destination(url);
        for (int attempt = 0; attempt < MAX_CREATION_ATTEMPTS; attempt++) {
            String code = codeGenerator.generate();
            if (repository.insert(code, destination)) {
                return new CreatedUrl(code, publicOrigin + "/" + code, destination);
            }
        }
        throw new UrlServiceException(CODE_ALLOCATION_EXHAUSTED);
    }

    public URI recordRedirect(String code) {
        return repository.incrementClicksAndGetDestination(code)
                .map(URI::create)
                .orElseThrow(() -> new UrlServiceException(LINK_NOT_FOUND));
    }

    public UrlAnalytics getAnalytics(String code) {
        long count = repository.findClickCount(code)
                .orElseThrow(() -> new UrlServiceException(LINK_NOT_FOUND));
        return new UrlAnalytics(code, count);
    }
}
