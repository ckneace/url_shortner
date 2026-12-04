package com.example.urlshortener.service;

import java.net.URI;
import java.net.URISyntaxException;

import static com.example.urlshortener.service.UrlServiceException.Reason.INVALID_DESTINATION;

/** Validates destination URLs and the configured public origin without network access. */
final class UrlValidator {
    private static final int DESTINATION_BYTE_LIMIT = 2048;

    private UrlValidator() {}

    static String destination(String input) {
        URI uri = parseHttpUri(input);
        if (uri == null) {
            throw new UrlServiceException(INVALID_DESTINATION);
        }
        // Serializing to ASCII makes the string length equal to its UTF-8 byte length.
        String destination = uri.toASCIIString();
        if (destination.length() > DESTINATION_BYTE_LIMIT) {
            throw new UrlServiceException(INVALID_DESTINATION);
        }
        return destination;
    }

    static String publicOrigin(String input) {
        URI uri = parseHttpUri(input);
        if (uri == null || uri.getRawQuery() != null || uri.getRawFragment() != null
                || !(uri.getRawPath().isEmpty() || uri.getRawPath().equals("/"))) {
            throw new IllegalArgumentException("PUBLIC_BASE_URL must be an HTTP or HTTPS origin");
        }
        return uri.getScheme() + "://" + uri.getRawAuthority();
    }

    private static URI parseHttpUri(String input) {
        if (input == null || input.isEmpty() || !input.equals(input.strip())
                || input.chars().anyMatch(Character::isISOControl)) {
            return null;
        }
        try {
            URI uri = new URI(input);
            String scheme = uri.getScheme();
            if (!("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))
                    || uri.getHost() == null || uri.getRawUserInfo() != null || uri.getPort() > 65535) {
                return null;
            }
            return uri;
        } catch (URISyntaxException ignored) {
            return null;
        }
    }
}
