package com.example.urlshortener.controller;

import java.io.IOException;
import java.net.URI;
import java.util.List;

import com.example.urlshortener.model.CreatedUrl;
import com.example.urlshortener.model.UrlAnalytics;
import com.example.urlshortener.service.UrlService;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectReader;
import jakarta.servlet.http.HttpServletRequest;

import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

/** Handles link creation, redirect, and analytics requests. */
@RestController
public class UrlController {
    private static final int MAX_BODY_BYTES = 16 * 1024;

    private final UrlService service;
    private final ObjectReader json;

    public UrlController(UrlService service, ObjectMapper objectMapper) {
        this.service = service;
        this.json = objectMapper.readerFor(JsonNode.class)
                .with(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    }

    @PostMapping(path = "/api/urls", consumes = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<CreatedUrl> create(HttpServletRequest request) {
        requireLiteralPath(request, "/api/urls");
        JsonNode body = readJson(request);
        if (!body.isObject() || body.size() > (body.has("url") ? 1 : 0)) {
            throw new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", "Expected an object with only a url field.");
        }
        JsonNode url = body.get("url");
        if (url == null || !url.isTextual()) {
            throw new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_URL", "The url field must be a valid HTTP or HTTPS URL.");
        }
        return ResponseEntity.status(HttpStatus.CREATED).body(service.create(url.textValue()));
    }

    @GetMapping("/{code}")
    public ResponseEntity<Void> redirect(@PathVariable("code") String code, HttpServletRequest request) {
        requireLiteralPath(request, "/" + code);
        return ResponseEntity.status(HttpStatus.FOUND)
                .location(URI.create(service.redirect(code)))
                .cacheControl(CacheControl.noStore())
                .build();
    }

    @RequestMapping(path = "/{code}", method = RequestMethod.HEAD)
    public void head(@PathVariable("code") String code, HttpServletRequest request)
            throws HttpRequestMethodNotSupportedException {
        requireLiteralPath(request, "/" + code);
        throw new HttpRequestMethodNotSupportedException("HEAD", List.of("GET"));
    }

    @GetMapping("/api/urls/{code}/analytics")
    public UrlAnalytics analytics(@PathVariable("code") String code, HttpServletRequest request) {
        requireLiteralPath(request, "/api/urls/" + code + "/analytics");
        return service.analytics(code);
    }

    private JsonNode readJson(HttpServletRequest request) {
        try {
            if (request.getContentLengthLong() > MAX_BODY_BYTES) {
                throw oversizedBody();
            }
            byte[] bytes = request.getInputStream().readNBytes(MAX_BODY_BYTES + 1);
            if (bytes.length > MAX_BODY_BYTES) {
                throw oversizedBody();
            }
            return json.readValue(bytes);
        } catch (IOException exception) {
            throw new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_JSON", "The request body must contain one valid JSON value.");
        }
    }

    private static ApiProblem oversizedBody() {
        return new ApiProblem(HttpStatus.PAYLOAD_TOO_LARGE, "PAYLOAD_TOO_LARGE", "The request body exceeds 16 KiB.");
    }

    private static void requireLiteralPath(HttpServletRequest request, String path) {
        // MVC binds decoded path variables. The raw URI also exposes escapes and path parameters.
        if (!request.getRequestURI().equals(request.getContextPath() + path)) {
            throw new ApiProblem(HttpStatus.NOT_FOUND, "SHORT_URL_NOT_FOUND", "Short URL not found.");
        }
    }
}
