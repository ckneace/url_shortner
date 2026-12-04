package com.example.urlshortener.controller;

import java.io.IOException;
import java.time.Duration;

import com.example.urlshortener.service.FixedWindowRateLimiter;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.servlet.HandlerMapping;

/** Applies the optional creation quota before Spring reads the request body. */
@Component
@Profile("security-demo")
@ConditionalOnProperty(name = "shortener.creation-limit.enabled", havingValue = "true")
@Order(Ordered.HIGHEST_PRECEDENCE + 20)
class CreationRateLimitFilter extends OncePerRequestFilter {
    private final FixedWindowRateLimiter limiter;
    private final ObjectMapper json;

    CreationRateLimitFilter(ObjectMapper json,
            @Value("${shortener.creation-limit.attempts}") int attempts,
            @Value("${shortener.creation-limit.window-seconds}") long windowSeconds) {
        if (attempts < 1 || attempts > 100 || windowSeconds < 1 || windowSeconds > 3600) {
            throw new IllegalArgumentException("Invalid demo rate limit");
        }
        this.limiter = new FixedWindowRateLimiter(attempts, Duration.ofSeconds(windowSeconds));
        this.json = json;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        if (!"POST".equals(request.getMethod()) || !UrlController.CREATE_PATH.equals(request.getRequestURI())) {
            chain.doFilter(request, response);
            return;
        }
        long retryAfterSeconds = limiter.acquire(System.nanoTime());
        if (retryAfterSeconds == 0) {
            chain.doFilter(request, response);
            return;
        }

        request.setAttribute(HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE, UrlController.CREATE_PATH);
        var problem = new ApiProblem(HttpStatus.TOO_MANY_REQUESTS, "RATE_LIMITED", "Link creation quota exceeded");
        response.setStatus(problem.status().value());
        response.setHeader(HttpHeaders.RETRY_AFTER, Long.toString(retryAfterSeconds));
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        json.writeValue(response.getOutputStream(), problem.envelope(request));
    }
}
