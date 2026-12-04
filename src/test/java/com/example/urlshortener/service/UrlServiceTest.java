package com.example.urlshortener.service;

import com.example.urlshortener.model.CreatedUrl;
import com.example.urlshortener.repository.UrlRepository;
import org.junit.jupiter.api.Test;

import static com.example.urlshortener.service.UrlServiceException.Reason.CODE_ALLOCATION_EXHAUSTED;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class UrlServiceTest {
    private static final String DESTINATION = "https://example.org/page";
    private final UrlRepository repository = mock(UrlRepository.class);
    private final ShortCodeGenerator codeGenerator = mock(ShortCodeGenerator.class);
    private final UrlService service = new UrlService(repository, codeGenerator, "http://localhost:8080/");

    @Test
    void retriesACollisionAndReturnsTheInsertedCode() {
        when(codeGenerator.generate()).thenReturn("aaaaaaaaaa", "bbbbbbbbbb");
        when(repository.insert("bbbbbbbbbb", DESTINATION)).thenReturn(true);

        assertThat(service.create(DESTINATION))
                .isEqualTo(new CreatedUrl("bbbbbbbbbb", "http://localhost:8080/bbbbbbbbbb", DESTINATION));
        verify(repository).insert("aaaaaaaaaa", DESTINATION);
    }

    @Test
    void stopsAfterFiveCollisions() {
        when(codeGenerator.generate()).thenReturn("aaaaaaaaaa");

        assertThatThrownBy(() -> service.create(DESTINATION))
                .isInstanceOfSatisfying(UrlServiceException.class,
                        error -> assertThat(error.reason()).isEqualTo(CODE_ALLOCATION_EXHAUSTED));
        verify(repository, times(5)).insert("aaaaaaaaaa", DESTINATION);
    }
}
