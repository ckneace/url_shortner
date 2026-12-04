package com.example.urlshortener.controller;

import java.io.IOException;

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

    private final ObjectReader json;

    UrlRequestBodyReader(ObjectMapper mapper) {
        json = mapper.reader().with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS,
                DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);
    }

    String readUrl(HttpServletRequest request) throws IOException {
        if (request.getContentLengthLong() > BODY_LIMIT_BYTES) {
            throw bodyTooLarge();
        }
        // The bounded read also covers requests without a declared content length.
        byte[] bytes = request.getInputStream().readNBytes(BODY_LIMIT_BYTES + 1);
        if (bytes.length > BODY_LIMIT_BYTES) {
            throw bodyTooLarge();
        }
        JsonNode body = readJson(bytes);
        if (!body.isObject() || body.size() > 1 || (body.size() == 1 && !body.has("url"))) {
            throw new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", "Expected a JSON object containing url");
        }
        JsonNode url = body.path("url");
        return url.isTextual() ? url.textValue() : null;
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
