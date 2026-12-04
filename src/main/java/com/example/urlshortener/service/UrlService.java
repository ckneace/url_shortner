package com.example.urlshortener.service;

import java.util.regex.Pattern;

import com.example.urlshortener.model.CreatedUrl;
import com.example.urlshortener.model.UrlAnalytics;
import com.example.urlshortener.repository.UrlRepository;

import static com.example.urlshortener.service.UrlServiceException.Reason.CODE_ALLOCATION_EXHAUSTED;
import static com.example.urlshortener.service.UrlServiceException.Reason.SHORT_URL_NOT_FOUND;

/** Implements the creation, redirect, and analytics use cases. */
public class UrlService {
    private static final Pattern SHORT_CODE = Pattern.compile("[0-9A-Za-z]{10}");
    private static final int MAX_INSERT_ATTEMPTS = 5;

    private final UrlRepository repository;
    private final ShortCodeGenerator codeGenerator;
    private final String publicOrigin;

    public UrlService(UrlRepository repository, ShortCodeGenerator codeGenerator, String publicBaseUrl) {
        this.repository = repository;
        this.codeGenerator = codeGenerator;
        this.publicOrigin = UrlValidator.publicOrigin(publicBaseUrl);
    }

    public CreatedUrl create(String value) {
        String destination = UrlValidator.destination(value);
        for (int attempt = 0; attempt < MAX_INSERT_ATTEMPTS; attempt++) {
            String code = codeGenerator.generate();
            if (repository.insert(code, destination)) {
                return new CreatedUrl(code, publicOrigin + "/" + code, destination);
            }
        }
        throw new UrlServiceException(CODE_ALLOCATION_EXHAUSTED);
    }

    /** Returns the destination after the repository's atomic count update commits in autocommit mode. */
    public String redirect(String code) {
        requireCode(code);
        return repository.incrementAndFindOriginalUrl(code).orElseThrow(UrlService::notFound);
    }

    public UrlAnalytics analytics(String code) {
        requireCode(code);
        long count = repository.findClickCount(code).orElseThrow(UrlService::notFound);
        return new UrlAnalytics(code, count);
    }

    private static void requireCode(String code) {
        if (code == null || !SHORT_CODE.matcher(code).matches()) {
            throw notFound();
        }
    }

    private static UrlServiceException notFound() {
        return new UrlServiceException(SHORT_URL_NOT_FOUND);
    }
}
