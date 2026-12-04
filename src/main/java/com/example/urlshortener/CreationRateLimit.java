package com.example.urlshortener;

import java.io.IOException;
import java.time.Duration;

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
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.servlet.HandlerMapping;

@Component
@Profile("security-demo")
@ConditionalOnProperty(name = "shortener.creation-limit.enabled", havingValue = "true")
@Order(Ordered.HIGHEST_PRECEDENCE + 20)
class CreationRateLimit extends OncePerRequestFilter {
    private final FixedWindow window;
    private final ObjectMapper json;

    CreationRateLimit(ObjectMapper json,
            @Value("${shortener.creation-limit.attempts}") int attempts,
            @Value("${shortener.creation-limit.window-seconds}") long windowSeconds) {
        if (attempts < 1 || attempts > 100 || windowSeconds < 1 || windowSeconds > 3600) {
            throw new IllegalArgumentException("Invalid demo rate limit");
        }
        this.window = new FixedWindow(attempts, Duration.ofSeconds(windowSeconds));
        this.json = json;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        if ("POST".equals(request.getMethod()) && UrlApi.CREATE.equals(request.getRequestURI())) {
            long wait = window.acquire(System.nanoTime());
            if (wait > 0) {
                request.setAttribute(HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE, UrlApi.CREATE);
                response.setStatus(429);
                response.setHeader(HttpHeaders.RETRY_AFTER, Long.toString(wait));
                response.setContentType(MediaType.APPLICATION_JSON_VALUE);
                json.writeValue(response.getOutputStream(),
                        new ApiProblem(429, "RATE_LIMITED", "Link creation quota exceeded").envelope(request));
                return;
            }
        }
        chain.doFilter(request, response);
    }
}

final class FixedWindow {
    private static final long NANOS_PER_SECOND = Duration.ofSeconds(1).toNanos();
    private final int limit;
    private final long windowNanos;
    private boolean started;
    private long windowStart;
    private int used;

    FixedWindow(int limit, Duration duration) {
        this.limit = limit;
        this.windowNanos = duration.toNanos();
    }

    synchronized long acquire(long now) {
        if (!started || now - windowStart >= windowNanos) {
            started = true;
            windowStart = now;
            used = 0;
        }
        if (used < limit) {
            used++;
            return 0;
        }
        long remaining = windowNanos - (now - windowStart);
        return (remaining - 1) / NANOS_PER_SECOND + 1;
    }
}
