package com.example.urlshortener.service;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

import static com.example.urlshortener.service.UrlServiceException.Reason.INVALID_DESTINATION;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class UrlValidatorTest {
    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {
            " /relative", "/relative", "https://", "https:/not-a-host", "http://host:99999/",
            "ftp://example.org", "javascript:alert(1)", "https://user@example.org",
            " https://example.org", "https://example.org\n/path", "https://example.org\\wrong"
    })
    void rejectsInvalidDestinations(String value) {
        assertThatThrownBy(() -> UrlValidator.destination(value))
                .isInstanceOfSatisfying(UrlServiceException.class,
                        error -> assertThat(error.reason()).isEqualTo(INVALID_DESTINATION));
    }

    @Test
    void lengthAppliesAfterAsciiConversionAndKeepsExistingEscapes() {
        assertThat(UrlValidator.destination("https://example.org/café?q=a%20b#frag"))
                .isEqualTo("https://example.org/caf%C3%A9?q=a%20b#frag");
        String prefix = "https://example.org/";
        assertThat(UrlValidator.destination(prefix + "a".repeat(2048 - prefix.length()))).hasSize(2048);
        assertThatThrownBy(() -> UrlValidator.destination(prefix + "é".repeat(400)))
                .isInstanceOf(UrlServiceException.class);
    }

    @Test
    void requiresAnOriginForThePublicBaseUrl() {
        assertThat(UrlValidator.publicOrigin("https://short.example.org/")).isEqualTo("https://short.example.org");
        assertThatThrownBy(() -> UrlValidator.publicOrigin("https://short.example.org/path"))
                .isInstanceOf(IllegalArgumentException.class);
    }
}
