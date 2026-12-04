package com.example.urlshortener.service;

import java.net.URI;
import java.net.URISyntaxException;

import static com.example.urlshortener.service.UrlServiceException.Reason.INVALID_DESTINATION;

/** Validates URL syntax locally and converts accepted destinations to ASCII. */
public final class UrlValidator {
    private static final int MAX_DESTINATION_BYTES = 2048;

    private UrlValidator() {
    }

    public static String destination(String value) {
        URI uri = parseHttpUri(value);
        if (uri == null) {
            throw new UrlServiceException(INVALID_DESTINATION);
        }
        String ascii = uri.normalize().toASCIIString();
        if (ascii.length() > MAX_DESTINATION_BYTES) {
            throw new UrlServiceException(INVALID_DESTINATION);
        }
        return ascii;
    }

    public static String publicOrigin(String value) {
        URI uri = parseHttpUri(value);
        if (uri == null || uri.getRawQuery() != null || uri.getRawFragment() != null
                || (!uri.getRawPath().isEmpty() && !uri.getRawPath().equals("/"))) {
            throw new IllegalArgumentException("shortener.public-base-url must be an HTTP or HTTPS origin.");
        }
        return uri.getScheme() + "://" + uri.getRawAuthority();
    }

    private static URI parseHttpUri(String value) {
        if (value == null || value.codePoints().anyMatch(point -> point >= 0xD800 && point <= 0xDFFF)) {
            return null;
        }
        try {
            URI uri = new URI(value);
            if ((!"http".equalsIgnoreCase(uri.getScheme()) && !"https".equalsIgnoreCase(uri.getScheme()))
                    || uri.getHost() == null || uri.getRawUserInfo() != null
                    || uri.getPort() > 65535 || uri.getRawAuthority().endsWith(":")) {
                return null;
            }
            return uri;
        } catch (URISyntaxException exception) {
            return null;
        }
    }
}
