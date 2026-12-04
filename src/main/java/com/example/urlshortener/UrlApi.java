package com.example.urlshortener;

import java.io.IOException;

import com.fasterxml.jackson.core.JacksonException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

@RestController
class UrlApi {
    static final String CREATE = "/api/urls";
    private static final String CODE = "{shortCode:[0-9A-Za-z]{10}}";
    private static final String REDIRECT = "/" + CODE;
    private static final String ANALYTICS = CREATE + "/" + CODE + "/analytics";
    private static final int BODY_LIMIT = 16 * 1024;

    private final UrlService service;
    private final ObjectMapper json;

    UrlApi(UrlService service, ObjectMapper json) {
        this.service = service;
        this.json = json;
    }

    @PostMapping(path = CREATE, consumes = MediaType.APPLICATION_JSON_VALUE)
    ResponseEntity<UrlService.CreatedLink> create(HttpServletRequest request) throws IOException {
        requireLiteralPath(request, CREATE);
        if (request.getContentLengthLong() > BODY_LIMIT) {
            throw bodyTooLarge();
        }
        byte[] bytes = request.getInputStream().readNBytes(BODY_LIMIT + 1);
        if (bytes.length > BODY_LIMIT) {
            throw bodyTooLarge();
        }
        JsonNode body;
        try {
            body = json.reader().with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS,
                    DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY).readTree(bytes);
        } catch (JacksonException ex) {
            throw invalidJson();
        }
        if (body == null || body.isMissingNode()) {
            throw invalidJson();
        }
        if (!body.isObject() || body.size() > 1 || (body.size() == 1 && !body.has("url"))) {
            throw new ApiProblem(400, "INVALID_REQUEST", "Expected a JSON object containing url");
        }
        JsonNode url = body.path("url");
        return ResponseEntity.status(201).body(service.create(url.isTextual() ? url.textValue() : null));
    }

    @GetMapping(REDIRECT)
    ResponseEntity<Void> redirect(@PathVariable String shortCode, HttpServletRequest request) {
        requireLiteralPath(request, "/" + shortCode);
        return ResponseEntity.status(302).location(service.redirect(shortCode))
                .cacheControl(CacheControl.noStore()).build();
    }

    @GetMapping(ANALYTICS)
    UrlService.Analytics analytics(@PathVariable String shortCode, HttpServletRequest request) {
        requireLiteralPath(request, CREATE + "/" + shortCode + "/analytics");
        return service.analytics(shortCode);
    }

    @RequestMapping(path = {REDIRECT, ANALYTICS}, method = RequestMethod.HEAD)
    ResponseEntity<Void> head() {
        return ResponseEntity.status(405).header(HttpHeaders.ALLOW, "GET").build();
    }

    private static void requireLiteralPath(HttpServletRequest request, String path) {
        if (!request.getRequestURI().equals(path)) {
            throw ApiProblem.missing();
        }
    }

    private static ApiProblem bodyTooLarge() {
        return new ApiProblem(413, "PAYLOAD_TOO_LARGE", "Request body exceeds 16 KiB");
    }

    private static ApiProblem invalidJson() {
        return new ApiProblem(400, "INVALID_JSON", "Request body must be valid JSON");
    }
}
