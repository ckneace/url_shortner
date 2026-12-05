package com.example.urlshortener.controller;

import java.io.IOException;
import java.util.Set;

import com.example.urlshortener.model.CreateUrlRequest;
import com.fasterxml.jackson.core.JacksonException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectReader;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

/** Reads and validates the bounded JSON body for the link-creation endpoint. */
@Component
class UrlRequestBodyReader {
    private static final int BODY_LIMIT_BYTES = 16 * 1024;
    private static final Set<String> ALLOWED_FIELDS = Set.of("url", "expiresAt");

    private final ObjectReader json;

    UrlRequestBodyReader(ObjectMapper mapper) {
        json = mapper.reader().with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS,
                DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);
    }

    CreateUrlRequest read(HttpServletRequest request) throws IOException {
        if (request.getContentLengthLong() > BODY_LIMIT_BYTES) {
            throw bodyTooLarge();
        }
        // The bounded read also covers requests without a declared content length.
        byte[] bytes = request.getInputStream().readNBytes(BODY_LIMIT_BYTES + 1);
        if (bytes.length > BODY_LIMIT_BYTES) {
            throw bodyTooLarge();
        }
        JsonNode body = readJson(bytes);
        if (!hasAllowedShape(body)) {
            throw new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", "Expected a JSON object containing url");
        }
        JsonNode expiresAt = body.path("expiresAt");
        if (!expiresAt.isMissingNode() && !expiresAt.isNull() && !expiresAt.isTextual()) {
            throw ApiProblem.invalidExpiration();
        }
        JsonNode url = body.path("url");
        return new CreateUrlRequest(url.textValue(), expiresAt.textValue());
    }

    private static boolean hasAllowedShape(JsonNode body) {
        return body.isObject()
                && body.properties().stream().allMatch(field -> ALLOWED_FIELDS.contains(field.getKey()));
    }

    private JsonNode readJson(byte[] bytes) throws IOException {
        try {
            JsonNode body = json.readTree(bytes);
            if (body == null || body.isMissingNode()) {
                throw invalidJson();
            }
            return body;
        } catch (JacksonException ignored) {
            throw invalidJson();
        }
    }

    private static ApiProblem bodyTooLarge() {
        return new ApiProblem(HttpStatus.PAYLOAD_TOO_LARGE, "PAYLOAD_TOO_LARGE", "Request body exceeds 16 KiB");
    }

    private static ApiProblem invalidJson() {
        return new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_JSON", "Request body must be valid JSON");
    }
}
