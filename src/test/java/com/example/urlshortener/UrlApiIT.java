package com.example.urlshortener;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.IntStream;
import javax.sql.DataSource;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.test.util.TestPropertyValues;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.ConfigurableApplicationContext;

import static org.assertj.core.api.Assertions.assertThat;

class UrlApiIT {
    private static final String DESTINATION = "https://example.org/article?q=original";
    private static final String SCHEMA = "shortener_it_" + UUID.randomUUID().toString().replace("-", "");
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient CLIENT = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(5)).version(HttpClient.Version.HTTP_1_1).build();
    private static ConfigurableApplicationContext baseline;

    @BeforeAll
    static void start() {
        baseline = launch("");
    }

    @AfterAll
    static void stop() {
        if (baseline != null) {
            baseline.close();
        }
        CLIENT.close();
    }

    @Test
    void createsAndRedirectsUsingTheConfiguredOriginAndOriginalDestination() throws Exception {
        String first = create(baseline, DESTINATION);
        assertThat(create(baseline, DESTINATION)).isNotEqualTo(first);
        assertThat(analytics(baseline, first)).isZero();

        var redirect = get(baseline, "/" + first + "?q=ignore");
        assertThat(redirect.statusCode()).isEqualTo(302);
        assertThat(redirect.headers().firstValue("Location")).contains(DESTINATION);
        assertThat(redirect.headers().firstValue("Cache-Control")).contains("no-store");
        assertThat(analytics(baseline, first)).isEqualTo(1);
        assertThat(analytics(baseline, first)).isEqualTo(1);

        var head = CLIENT.send(request(baseline, "/" + first)
                .method("HEAD", HttpRequest.BodyPublishers.noBody()).build(), HttpResponse.BodyHandlers.ofString());
        assertThat(head.statusCode()).isEqualTo(405);
        assertThat(analytics(baseline, first)).isEqualTo(1);
        assertThat(get(baseline, "/" + first + "/").statusCode()).isEqualTo(404);
        String encoded = String.format("%%%02X", (int) first.charAt(0)) + first.substring(1);
        assertThat(get(baseline, "/" + encoded).statusCode()).isEqualTo(404);
        assertThat(get(baseline, "/api/urls/------------/analytics").statusCode()).isEqualTo(404);
        assertThat(get(baseline, "/%s".formatted("0".repeat(10))).statusCode()).isEqualTo(404);
        assertThat(get(baseline, "/api/urls/0000000000/analytics").statusCode()).isEqualTo(404);
    }

    @Test
    void countsAllOneHundredConcurrentRedirects() throws Exception {
        String code = create(baseline, DESTINATION);
        var responses = IntStream.range(0, 100)
                .mapToObj(i -> CLIENT.sendAsync(request(baseline, "/" + code).GET().build(),
                        HttpResponse.BodyHandlers.discarding()))
                .toList();

        assertThat(responses).allSatisfy(response ->
                assertThat(response.join().statusCode()).isEqualTo(302));
        assertThat(analytics(baseline, code)).isEqualTo(100);
    }

    @Test
    void preservesLinksAndCountsAcrossApplicationRestart() throws Exception {
        String code;
        try (var first = launch("")) {
            code = create(first, DESTINATION);
            assertThat(get(first, "/" + code).statusCode()).isEqualTo(302);
        }
        try (var restarted = launch("")) {
            assertThat(analytics(restarted, code)).isEqualTo(1);
            assertThat(get(restarted, "/" + code).headers().firstValue("location")).contains(DESTINATION);
        }
    }

    @Test
    void rejectsBadBodiesAndNeverFetchesDestination() throws Exception {
        assertError(post(baseline, "{", "application/json"), 400, "INVALID_JSON");
        assertError(post(baseline, "{\"url\":\"https://example.org\",\"url\":\"https://example.org\"}",
                "application/json"), 400, "INVALID_JSON");
        assertError(post(baseline, "[]", "application/json"), 400, "INVALID_REQUEST");
        assertError(post(baseline, "{}", "application/json"), 400, "INVALID_URL");
        assertError(post(baseline, "{\"url\":3}", "application/json"), 400, "INVALID_URL");
        assertError(post(baseline, "{\"url\":\"file:///tmp/item\"}", "application/json"), 400, "INVALID_URL");
        assertError(post(baseline, "{}", "text/plain"), 415, "UNSUPPORTED_MEDIA_TYPE");
        assertError(post(baseline, " ".repeat(16 * 1024 + 1), "application/json"), 413, "PAYLOAD_TOO_LARGE");

        AtomicInteger visits = new AtomicInteger();
        HttpServer trap = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        trap.createContext("/", incoming -> {
            visits.incrementAndGet();
            incoming.sendResponseHeaders(200, -1);
            incoming.close();
        });
        trap.start();
        try {
            create(baseline, "http://127.0.0.1:" + trap.getAddress().getPort() + "/trap");
            assertThat(visits).hasValue(0);
        } finally {
            trap.stop(0);
        }
    }

    @Test
    void returns503AndDoesNotRedirectWhenTheCounterCannotCommit() throws Exception {
        String code = create(baseline, DESTINATION);
        try (var connection = baseline.getBean(DataSource.class).getConnection()) {
            connection.setAutoCommit(false);
            try (var lock = connection.prepareStatement(
                    "SELECT short_code FROM url_mappings WHERE short_code = ? FOR UPDATE")) {
                lock.setString(1, code);
                lock.execute();
                var response = get(baseline, "/" + code);
                assertError(response, 503, "STORAGE_UNAVAILABLE");
                assertThat(response.headers().firstValue("Location")).isEmpty();
            } finally {
                connection.rollback();
            }
        }
        assertThat(analytics(baseline, code)).isZero();
    }

    @Test
    void securityDemoLimitsCreationOnlyAndLeavesBaselineUnlimited() throws Exception {
        try (var demo = launch("security-demo")) {
            String code = create(demo, DESTINATION);
            for (int attempt = 1; attempt < 10; attempt++) {
                create(demo, DESTINATION);
            }
            var rejected = post(demo, "{", "application/json");
            assertError(rejected, 429, "RATE_LIMITED");
            assertThat(rejected.headers().firstValue("Retry-After").orElseThrow())
                    .satisfies(wait -> assertThat(Long.parseLong(wait)).isBetween(1L, 60L));
            assertThat(get(demo, "/" + code).statusCode()).isEqualTo(302);
            assertThat(analytics(demo, code)).isEqualTo(1);
        }
        for (int attempt = 0; attempt < 11; attempt++) {
            create(baseline, DESTINATION);
        }
    }

    private static ConfigurableApplicationContext launch(String profile) {
        String url = System.getenv("TEST_DATABASE_URL");
        String username = System.getenv("TEST_DATABASE_USERNAME");
        if (url == null || !url.matches("jdbc:postgresql://(?:127\\.0\\.0\\.1|localhost):[0-9]+/[a-zA-Z0-9_]+")
                || username == null || username.isBlank()) {
            throw new IllegalStateException("Set TEST_DATABASE_URL to a disposable loopback PostgreSQL database"
                    + " and set TEST_DATABASE_USERNAME before running mvn verify");
        }
        String password = System.getenv().getOrDefault("TEST_DATABASE_PASSWORD", "");
        return new SpringApplicationBuilder(Application.class)
                .initializers(context -> TestPropertyValues.of(
                        "server.port=0",
                        "spring.datasource.url=" + url,
                        "spring.datasource.username=" + username,
                        "spring.datasource.password=" + password,
                        "spring.datasource.hikari.data-source-properties.currentSchema=" + SCHEMA,
                        "spring.flyway.schemas=" + SCHEMA,
                        "shortener.public-base-url=http://short.example.test").applyTo(context))
                .run("--spring.profiles.active=" + profile, "--logging.level.root=WARN", "--spring.main.banner-mode=off");
    }

    private static String create(ConfigurableApplicationContext app, String destination) throws Exception {
        var response = post(app, JSON.writeValueAsString(Map.of("url", destination)), "application/json");
        assertThat(response.statusCode()).isEqualTo(201);
        JsonNode created = JSON.readTree(response.body());
        String code = created.path("shortCode").asText();
        assertThat(code).matches("[0-9A-Za-z]{10}");
        assertThat(created.path("shortUrl").asText()).isEqualTo("http://short.example.test/" + code);
        assertThat(created.path("originalUrl").asText()).isEqualTo(destination);
        return code;
    }

    private static long analytics(ConfigurableApplicationContext app, String code) throws Exception {
        var response = get(app, "/api/urls/" + code + "/analytics");
        assertThat(response.statusCode()).isEqualTo(200);
        JsonNode analytics = JSON.readTree(response.body());
        assertThat(analytics.path("shortCode").asText()).isEqualTo(code);
        return analytics.path("clickCount").asLong(-1);
    }

    private static void assertError(HttpResponse<String> response, int status, String code) throws IOException {
        assertThat(response.statusCode()).isEqualTo(status);
        JsonNode error = JSON.readTree(response.body()).path("error");
        assertThat(error.path("code").asText()).isEqualTo(code);
        assertThat(error.path("requestId").asText()).isNotBlank();
        assertThat(response.headers().firstValue("X-Request-Id")).contains(error.path("requestId").asText());
    }

    private static HttpResponse<String> post(ConfigurableApplicationContext app, String body, String mediaType)
            throws IOException, InterruptedException {
        return CLIENT.send(request(app, "/api/urls").header("Content-Type", mediaType)
                .header("X-Forwarded-Host", "untrusted.example")
                .POST(HttpRequest.BodyPublishers.ofString(body)).build(), HttpResponse.BodyHandlers.ofString());
    }

    private static HttpResponse<String> get(ConfigurableApplicationContext app, String path)
            throws IOException, InterruptedException {
        return CLIENT.send(request(app, path).GET().build(), HttpResponse.BodyHandlers.ofString());
    }

    private static HttpRequest.Builder request(ConfigurableApplicationContext app, String path) {
        int port = ((ServletWebServerApplicationContext) app).getWebServer().getPort();
        return HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(15));
    }
}
