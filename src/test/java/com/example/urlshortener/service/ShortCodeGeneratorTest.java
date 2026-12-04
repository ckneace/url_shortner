package com.example.urlshortener.service;

import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class ShortCodeGeneratorTest {
    @Test
    void secureCodesUseTheConfiguredAlphabet() {
        assertThat(new ShortCodeGenerator().generate()).matches("[0-9A-Za-z]{10}");
    }
}
