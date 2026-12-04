package com.example.urlshortener;

import com.example.urlshortener.repository.UrlRepository;
import com.example.urlshortener.service.ShortCodeGenerator;
import com.example.urlshortener.service.UrlService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

/** Starts the Spring Boot URL shortener and discovers its adapters. */
@SpringBootApplication
public class Application {
    public static void main(String[] args) {
        SpringApplication.run(Application.class, args);
    }

    @Bean
    UrlService urlService(UrlRepository repository, @Value("${shortener.public-base-url}") String publicOrigin) {
        return new UrlService(repository, new ShortCodeGenerator(), publicOrigin);
    }
}
