package com.example.urlshortener.controller;

import java.io.IOException;

import com.example.urlshortener.model.CreatedUrl;
import com.example.urlshortener.model.UrlAnalytics;
import com.example.urlshortener.service.UrlService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

/** Exposes link creation, redirects, and analytics over HTTP. */
@RestController
class UrlController {
    static final String CREATE_PATH = "/api/urls";
    private static final String CODE_SEGMENT = "{shortCode:[0-9A-Za-z]{10}}";
    private static final String REDIRECT_PATH = "/" + CODE_SEGMENT;
    private static final String ANALYTICS_PATH = CREATE_PATH + "/" + CODE_SEGMENT + "/analytics";

    private final UrlService service;
    private final UrlRequestBodyReader bodyReader;

    UrlController(UrlService service, UrlRequestBodyReader bodyReader) {
        this.service = service;
        this.bodyReader = bodyReader;
    }

    @PostMapping(path = CREATE_PATH, consumes = MediaType.APPLICATION_JSON_VALUE)
    ResponseEntity<CreatedUrl> create(HttpServletRequest request) throws IOException {
        requireLiteralPath(request, CREATE_PATH);
        return ResponseEntity.status(HttpStatus.CREATED).body(service.create(bodyReader.readUrl(request)));
    }

    @GetMapping(REDIRECT_PATH)
    ResponseEntity<Void> redirect(@PathVariable String shortCode, HttpServletRequest request) {
        requireLiteralPath(request, "/" + shortCode);
        return ResponseEntity.status(HttpStatus.FOUND).location(service.recordRedirect(shortCode))
                .cacheControl(CacheControl.noStore()).build();
    }

    @GetMapping(ANALYTICS_PATH)
    UrlAnalytics analytics(@PathVariable String shortCode, HttpServletRequest request) {
        requireLiteralPath(request, CREATE_PATH + "/" + shortCode + "/analytics");
        return service.getAnalytics(shortCode);
    }

    @RequestMapping(path = {REDIRECT_PATH, ANALYTICS_PATH}, method = RequestMethod.HEAD)
    ResponseEntity<Void> head() {
        // Spring can fall back to GET for HEAD. That must not create an analytics event.
        return ResponseEntity.status(HttpStatus.METHOD_NOT_ALLOWED).header(HttpHeaders.ALLOW, "GET").build();
    }

    private static void requireLiteralPath(HttpServletRequest request, String expectedPath) {
        // Routing may decode path characters. Only literal short-code paths are valid.
        if (!request.getRequestURI().equals(expectedPath)) {
            throw ApiProblem.notFound();
        }
    }
}
