package com.example.urlshortener;

import java.io.IOException;
import java.util.UUID;

import com.example.urlshortener.repository.UrlRepository;
import com.example.urlshortener.service.ShortCodeGenerator;
import com.example.urlshortener.service.UrlService;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.core.Ordered;
import org.springframework.web.filter.OncePerRequestFilter;

/** Starts the URL shortener and establishes request correlation before MVC dispatch. */
@SpringBootApplication
public class Application {
    public static final String REQUEST_ID_HEADER = "X-Request-Id";
    public static final String REQUEST_ID_ATTRIBUTE = Application.class.getName() + ".requestId";

    public static void main(String[] args) {
        SpringApplication.run(Application.class, args);
    }

    @Bean
    ShortCodeGenerator shortCodeGenerator() {
        return new ShortCodeGenerator();
    }

    @Bean
    UrlService urlService(UrlRepository repository, ShortCodeGenerator codeGenerator,
            @Value("${shortener.public-base-url}") String publicBaseUrl) {
        return new UrlService(repository, codeGenerator, publicBaseUrl);
    }

    @Bean
    FilterRegistrationBean<OncePerRequestFilter> requestCorrelationFilter() {
        var registration = new FilterRegistrationBean<OncePerRequestFilter>(new RequestCorrelationFilter());
        registration.setOrder(Ordered.HIGHEST_PRECEDENCE);
        return registration;
    }

    /** Assigns a server-generated ID to every request that reaches the application. */
    private static final class RequestCorrelationFilter extends OncePerRequestFilter {
        @Override
        protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
                throws ServletException, IOException {
            String requestId = UUID.randomUUID().toString();
            request.setAttribute(REQUEST_ID_ATTRIBUTE, requestId);
            response.setHeader(REQUEST_ID_HEADER, requestId);
            chain.doFilter(request, response);
        }
    }
}
