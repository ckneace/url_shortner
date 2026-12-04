package com.example.urlshortener;

import java.net.URI;
import java.net.URISyntaxException;
import java.security.SecureRandom;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.stereotype.Service;

@Service
class UrlService {
    private static final int MAX_ATTEMPTS = 5;

    private final LinkStore store;
    private final ShortCodes codes;
    private final String publicBase;

    UrlService(LinkStore store, ShortCodes codes, @Value("${shortener.public-base-url}") String publicBase) {
        this.store = store;
        this.codes = codes;
        this.publicBase = Urls.origin(publicBase);
    }

    CreatedLink create(String url) {
        String destination = Urls.destination(url);
        for (int attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
            String code = codes.next();
            if (store.insert(code, destination)) {
                return new CreatedLink(code, publicBase + "/" + code, destination);
            }
        }
        throw new ApiProblem(503, "CODE_SPACE_RETRY_EXHAUSTED", "Could not allocate a short code");
    }

    URI redirect(String code) {
        return store.countAndGetDestination(code).map(URI::create).orElseThrow(ApiProblem::missing);
    }

    Analytics analytics(String code) {
        long count = store.clickCount(code).orElseThrow(ApiProblem::missing);
        return new Analytics(code, count);
    }

    record CreatedLink(String shortCode, String shortUrl, String originalUrl) {}
    record Analytics(String shortCode, long clickCount) {}
}

@Component
class ShortCodes {
    private static final String ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    private final SecureRandom random = new SecureRandom();

    String next() {
        var code = new StringBuilder(10);
        for (int i = 0; i < 10; i++) {
            code.append(ALPHABET.charAt(random.nextInt(ALPHABET.length())));
        }
        return code.toString();
    }
}

final class Urls {
    private Urls() {}

    static String destination(String input) {
        URI uri = parse(input);
        if (uri == null || uri.toASCIIString().length() > 2048) {
            throw new ApiProblem(400, "INVALID_URL", "url must be an absolute HTTP or HTTPS URL of at most 2048 bytes");
        }
        return uri.toASCIIString();
    }

    static String origin(String input) {
        URI uri = parse(input);
        if (uri == null || uri.getRawQuery() != null || uri.getRawFragment() != null
                || !(uri.getRawPath().isEmpty() || uri.getRawPath().equals("/"))) {
            throw new IllegalArgumentException("PUBLIC_BASE_URL must be an HTTP or HTTPS origin");
        }
        return uri.getScheme() + "://" + uri.getRawAuthority();
    }

    private static URI parse(String input) {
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
        } catch (URISyntaxException e) {
            return null;
        }
    }
}
