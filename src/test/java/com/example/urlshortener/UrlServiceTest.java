package com.example.urlshortener;

import java.time.Duration;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class UrlServiceTest {
    private static final String DESTINATION = "https://example.org/page";
    private final LinkStore store = mock(LinkStore.class);
    private final ShortCodes codes = mock(ShortCodes.class);
    private final UrlService service = new UrlService(store, codes, "http://localhost:8080/");

    @Test
    void retriesACollisionAndReturnsTheInsertedCode() {
        when(codes.next()).thenReturn("aaaaaaaaaa", "bbbbbbbbbb");
        when(store.insert("bbbbbbbbbb", DESTINATION)).thenReturn(true);

        assertThat(service.create(DESTINATION))
                .isEqualTo(new UrlService.CreatedLink("bbbbbbbbbb", "http://localhost:8080/bbbbbbbbbb", DESTINATION));
        verify(store).insert("aaaaaaaaaa", DESTINATION);
    }

    @Test
    void stopsAfterFiveCollisions() {
        when(codes.next()).thenReturn("aaaaaaaaaa");

        assertThatThrownBy(() -> service.create(DESTINATION))
                .isInstanceOfSatisfying(ApiProblem.class, error -> assertThat(error.status).isEqualTo(503));
        verify(store, times(5)).insert("aaaaaaaaaa", DESTINATION);
    }

    @Test
    void secureCodesUseTheConfiguredAlphabet() {
        assertThat(new ShortCodes().next()).matches("[0-9A-Za-z]{10}");
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {
            " /relative", "/relative", "https://", "https:/not-a-host", "http://host:99999/",
            "ftp://example.org", "javascript:alert(1)", "https://user@example.org",
            " https://example.org", "https://example.org\n/path", "https://example.org\\wrong"
    })
    void rejectsInvalidDestinations(String value) {
        assertThatThrownBy(() -> Urls.destination(value))
                .isInstanceOfSatisfying(ApiProblem.class, error -> assertThat(error.status).isEqualTo(400));
    }

    @Test
    void lengthAppliesAfterAsciiConversionAndKeepsExistingEscapes() {
        assertThat(Urls.destination("https://example.org/café?q=a%20b#frag"))
                .isEqualTo("https://example.org/caf%C3%A9?q=a%20b#frag");
        String prefix = "https://example.org/";
        assertThat(Urls.destination(prefix + "a".repeat(2048 - prefix.length()))).hasSize(2048);
        assertThatThrownBy(() -> Urls.destination(prefix + "é".repeat(400))).isInstanceOf(ApiProblem.class);
    }

    @Test
    void requiresAnOriginForThePublicBaseUrl() {
        assertThat(Urls.origin("https://short.example.org/")).isEqualTo("https://short.example.org");
        assertThatThrownBy(() -> Urls.origin("https://short.example.org/path"))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void windowReportsTimeToRetryAndResetsAtBoundary() {
        FixedWindow window = new FixedWindow(2, Duration.ofSeconds(60));
        assertThat(window.acquire(10)).isZero();
        assertThat(window.acquire(11)).isZero();
        assertThat(window.acquire(500_000_010)).isEqualTo(60);
        assertThat(window.acquire(59_500_000_010L)).isEqualTo(1);
        assertThat(window.acquire(60_000_000_010L)).isZero();
    }
}
