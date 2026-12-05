# URL Shortener System Design

- **Status:** Approved by the human reviewer with the Maven and PostgreSQL amendment
- **Revision:** 4
- **Date:** 2026-12-04
- **Requirements baseline:** externally supplied `REQUIREMENTS.md`, 127 lines, SHA-256 `0d40839d6102e3cd3a093312308208b0e3e03a097746e209ce49d92d9d90a7d9`
- **Repository state at review:** private repository cloned successfully with an empty `main` branch

## 1. Executive decision summary

The prototype consists of one Java 21 Spring Boot service built with Maven and a local PostgreSQL database. It has three product endpoints and one table for URL mappings. Spring JDBC handles prepared statements and connection pooling, and Flyway applies migrations at startup.

Approved defaults:

| Decision | Proposal |
|---|---|
| Runtime and build | Java 21, Apache Maven with pinned project dependencies |
| HTTP layer | Spring Boot with Spring MVC |
| Durable store | PostgreSQL with Spring JDBC and Flyway |
| Tests | JUnit 5 and real HTTP against a dedicated local PostgreSQL test database |
| Short code | 10-character, case-sensitive Base62, generated with a cryptographically secure RNG |
| Collision handling | Database primary key is authoritative; retry only uniqueness conflicts, at most five attempts |
| Redirect | `302 Found` |
| Analytics | Atomically increment before returning the redirect; database failure returns `503` and no redirect |
| Destination rules | Absolute HTTP/HTTPS only, at most 2,048 UTF-8 bytes after normalization, no embedded credentials, no server-side fetch |
| Duplicate destinations | Each create request gets a new code; no deduplication or idempotency in the baseline |
| Public URL | Built from trusted `PUBLIC_BASE_URL`, never the request `Host` header |
| Deployment | Local/test only; bind to `127.0.0.1` by default |

The reviewer selected Maven and PostgreSQL. Java 21 is available locally. Maven and PostgreSQL must be made available for the build and integration tests. Docker is optional. The Python coordinator uses a separate SQLite workflow database, as described in `ORCHESTRATION.md`.

## 2. Scope and interpretation

### 2.1 Controlling scope

The requirements document supplies the assignment baseline and identifies its product details as proposed interpretations. The reviewer approved both designs on 2026-12-04 and amended the service stack to use Maven and PostgreSQL. Scenario-specific approvals remain part of the executable workflow.

### 2.2 Prototype product scope

In scope after approval:

- Create one short link for a valid destination.
- Redirect a known code and return `404` for an unknown code.
- Return a total count of server-accepted redirect requests without lost concurrent increments.
- Preserve mappings and counts across process restarts.
- Return consistent, sanitized errors for malformed input and operational failures.
- Provide migrations and tests that support the later expiration brownfield exercise.

Out of scope for the first product baseline:

- Frontend, custom aliases, editing, deletion, link lists, QR codes, expiration, and destination deduplication.
- Authentication, authorization, rate limiting, billing, public deployment, TLS termination, malware detection, and high availability.
- Redis, queues, Kafka, object storage, containers, Kubernetes, microservices, or a CDN.
- Fetching, resolving, previewing, or checking destination URLs.

Expiration belongs to the separately approved brownfield scenario. V1 remains the greenfield schema and V2 adds the optional field.

### 2.3 Material ambiguities resolved by this proposal

| Ambiguity | Proposed answer | Why it matters |
|---|---|---|
| Which service stack applies? | Java 21, Spring Boot, Maven, and PostgreSQL. | The reviewer selected this stack and it requires a real PostgreSQL test environment. |
| Does analytics failure block redirect? | Yes. Increment atomically first; fail with `503` if it cannot commit. | Gives testable, internally consistent click semantics. |
| What is a click? | A redirect request whose counter transaction committed, not a person or confirmed visit. | Network loss after commit can still prevent browser navigation. |
| Duplicate destination behavior | Always create a new code. | Avoids unrequested canonicalization and ownership rules. |
| URL representation | Validate with `java.net.URI`; accept ASCII hostnames (including Punycode) and store its ASCII serialization. | Preserves escaped path, query and fragment values while keeping the `Location` header ASCII. |
| Embedded URL credentials | Reject. | Avoids preserving secrets in redirects, storage, or logs. |
| Code namespace | Exactly 10 Base62 characters. | Keeps routes unambiguous and collision probability very small. |
| Redirect query string | Ignore the query supplied to the short URL; do not append it to the destination. | Prevents surprising destination mutation. |
| `HEAD` redirect | Not supported in the baseline; return `405`. | Keeps click accounting unambiguous. |
| Public analytics | Allowed only in the local prototype. | Authentication is out of scope, but this is not safe for public deployment. |

## 3. Environment inspection

| Capability | Observed state | Design impact |
|---|---|---|
| Java/Javac | Temurin 21 LTS | Selected for the service. |
| Maven | Absent from PATH during review | Provision Maven or run the project wrapper once available. |
| PostgreSQL/`psql` | Absent from PATH during review | Provision a local PostgreSQL server and a disposable test database. |
| Docker | Absent from PATH during review | Use a native or existing local PostgreSQL instance. |
| Python and `sqlite3` | Python 3.9.6 and SQLite 3.54.0 verified for the port | Coordinator-only runtime and state store. |
| Git | 2.54.0 | Supports the workflow isolation design. |
| Repository | Empty, no first commit | A clean baseline commit is a mandatory pre-coding step. |

## 4. Architecture

```text
HTTP client
    |
    v
UrlController and ApiExceptionHandler (Spring MVC)
    |-- request ID, body limit, routing, response headers
    v
UrlService and UrlValidator (plain Java)
    |-- URL parsing and normalization
    |-- secure code generation and bounded collision retry
    |-- redirect/count consistency policy
    v
UrlRepository port implemented by JdbcUrlRepository
    v
Local PostgreSQL database
    |-- flyway_schema_history
    `-- url_mappings
```

The application remains one process and one deployable unit. Suggested internal modules are boundaries for testing, not separate services:

- Configuration validates bind address, port, PostgreSQL connection settings, and `PUBLIC_BASE_URL` before listening. The public base must be an HTTP(S) origin with no credentials, query, or fragment and with an empty or root path.
- `http-server`: body limits, route matching, request IDs, security headers, and error translation.
- `url-validator`: validates and normalizes destinations without network access.
- `short-code-generator`: injectable cryptographic Base62 generator.
- `url-service`: create, redirect/count, and analytics use cases.
- `url-repository`: prepared SQL statements and error classification.
- `migrations`: ordered, transactional schema changes.
- `logger`: structured, privacy-minimal operational records.

`UrlService` depends on the `UrlRepository` interface and receives a concrete `ShortCodeGenerator` at construction, which keeps collision behavior unit-testable without coupling the use case to Spring. Expiration validation currently reads `Instant.now()` directly; this revision does not introduce a clock abstraction. The PostgreSQL integration tests exercise the persisted expiration boundary, and a clock port should be added only if future time-based rules require more deterministic service-level tests.

## 5. API contract

### 5.1 Global conventions

- All management responses and errors are UTF-8 JSON.
- JSON requests must use `Content-Type: application/json`, optionally with a charset.
- The maximum request body is 16 KiB. The server stops reading and returns `413` once exceeded.
- `/api` and every `/api/*` path are reserved for management APIs and can never be a short-code route. A redirect code is exactly one root path segment matching `[0-9A-Za-z]{10}`.
- Route matching uses the URL path only. Encoded or malformed alternatives do not alias a valid short code.
- JSON responses include `Content-Type: application/json; charset=utf-8` and `X-Content-Type-Options: nosniff`.
- Unexpected exceptions are logged with a generated request ID, but SQL, filesystem paths, stack traces, and destination URLs are not returned to clients.
- Unknown routes return `404`; a known route with an unsupported method returns `405` with `Allow`.

Error envelope:

```json
{
  "error": {
    "code": "INVALID_URL",
    "message": "url must be an absolute HTTP or HTTPS URL",
    "requestId": "4f8d7c1c4a6f4492"
  }
}
```

The `code` is stable for tests and clients. The message is human-readable but not intended for programmatic parsing.

### 5.2 Create a short link

`POST /api/urls`

Request:

```json
{"url":"https://example.com/page"}
```

Rules:

1. Accept a JSON object with `url` and, after the brownfield upgrade, optional `expiresAt`.
2. Require a nonempty string with no leading/trailing whitespace or ASCII control characters.
3. Parse a hierarchical URI using `java.net.URI` and require a valid server authority.
4. Require HTTP or HTTPS, a valid host, and no user information. Use Punycode for internationalized hostnames.
5. Serialize with `toASCIIString()` and require the resulting representation to be at most 2,048 UTF-8 bytes.
6. Do not perform DNS resolution, an HTTP request, or any other destination probe.

Success: `201 Created`

```json
{
  "shortCode": "aZ83KmP2qR",
  "shortUrl": "http://127.0.0.1:8080/aZ83KmP2qR",
  "originalUrl": "https://example.com/page"
}
```

`shortUrl` is composed from the validated configuration value `PUBLIC_BASE_URL`. It must be an absolute HTTP(S) origin with no credentials, query, fragment, or path other than `/`; configuration normalizes away the trailing slash. The inbound `Host`, `Forwarded`, and `X-Forwarded-*` headers are never used for it.

An omitted or null `expiresAt` means the link never expires and leaves the existing response shape intact. A supplied expiration must be a future ISO 8601 timestamp with an offset and is returned in UTC at PostgreSQL's microsecond precision.

Expected failures:

| Status | Error code | Condition |
|---|---|---|
| `400` | `INVALID_JSON` | Body is not valid JSON. |
| `400` | `INVALID_REQUEST` | Body is not the expected object shape. |
| `400` | `INVALID_URL` | Missing, malformed, unsupported, credential-bearing, or excessive URL. |
| `400` | `INVALID_EXPIRATION` | Expiration has an invalid type or format, lacks an offset, or is outside the supported future range. |
| `413` | `PAYLOAD_TOO_LARGE` | Request body exceeds 16 KiB. |
| `415` | `UNSUPPORTED_MEDIA_TYPE` | Request is not JSON. |
| `503` | `STORAGE_UNAVAILABLE` | Persistence is unavailable or locked beyond the bounded timeout. |
| `503` | `CODE_SPACE_RETRY_EXHAUSTED` | Five uniqueness collisions occurred. |
| `500` | `INTERNAL_ERROR` | Secure randomness or another unexpected internal operation failed. |

### 5.3 Redirect

`GET /{shortCode}` where `shortCode` matches exactly `[0-9A-Za-z]{10}`.

For an active code, atomically increment the count and return:

```http
HTTP/1.1 302 Found
Location: https://example.com/page
Cache-Control: no-store
Content-Length: 0
```

`Cache-Control: no-store` prevents an intermediary from serving cached redirects that bypass this prototype's counter. A missing or malformed code returns the standard JSON `404` error `SHORT_URL_NOT_FOUND`. A database error returns `503` and no `Location` header.

An expired code returns `410 SHORT_URL_EXPIRED` with `Cache-Control: no-store` and without a `Location` header. The counter update only matches rows with a null expiration or an expiration after PostgreSQL statement time.

Only a successful counter commit qualifies as a server-accepted redirect. If the client disconnects after commit but before receiving the response, the count still increases. The metric is therefore not a confirmed page visit.

### 5.4 Analytics

`GET /api/urls/{shortCode}/analytics`

Success: `200 OK`

```json
{"shortCode":"aZ83KmP2qR","clickCount":42}
```

The read does not change the count. Expired links retain their analytics. Unknown or malformed codes return `404`. The endpoint is intentionally unauthenticated only in the local prototype.

## 6. Database and migrations

### 6.1 Initial schema

```sql
CREATE TABLE url_mappings (
    short_code   TEXT COLLATE "C" PRIMARY KEY
                 CHECK (short_code ~ '^[0-9A-Za-z]{10}$'),
    original_url TEXT NOT NULL
                 CHECK (octet_length(original_url) BETWEEN 1 AND 2048),
    click_count  BIGINT NOT NULL DEFAULT 0
                 CHECK (click_count >= 0),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

The primary key provides the required lookup index and enforces case-sensitive uniqueness. The application checks the serialized destination length before writing, and PostgreSQL enforces the same byte limit.

Flyway applies versioned SQL migrations from `src/main/resources/db/migration`. It records applied versions and checksums in `flyway_schema_history`, validates existing migrations, and stops application startup on a migration error. Add new versions for schema changes and keep applied migrations immutable.

The approved V2 migration adds `expires_at TIMESTAMPTZ` as a nullable column with no default. Existing mappings and counters remain intact. PostgreSQL still needs a table lock for this DDL. A source revert leaves V2 and its data in place, so a real production recovery requires separate review. [PostgreSQL ALTER TABLE documentation](https://www.postgresql.org/docs/17/sql-altertable.html)

### 6.2 PostgreSQL configuration

- Supply the JDBC URL and credentials through `SPRING_DATASOURCE_URL`, `SPRING_DATASOURCE_USERNAME`, and `SPRING_DATASOURCE_PASSWORD`.
- Use a small HikariCP pool, a bounded acquisition timeout, and bounded PostgreSQL statement and lock waits.
- Use PostgreSQL's default `READ COMMITTED` isolation and synchronous commit. Keep the server's data directory across service restarts.
- Use a dedicated, UTF-8 database and a non-superuser service role. Use a separate disposable database for integration tests.

## 7. Core algorithms and concurrency

### 7.1 Short-code creation

Generate ten characters using Java `SecureRandom.nextInt(62)` and the alphabet `0-9A-Za-z`.

```text
for attempt 1 through 5:
    code = secure_random_base62(10)
    INSERT(code, normalized_url) ON CONFLICT (short_code) DO NOTHING
    if one row inserted: return code
    if zero rows inserted: continue
    if statement failed: return controlled storage failure
return controlled collision-exhaustion failure
```

The primary key arbitrates concurrent inserts. The conflict target makes a zero-row result the retry signal for a short-code collision. Other SQL failures surface as storage errors.

The namespace contains `62^10`, approximately `8.39e17`, codes. At one million stored links, the birthday-bound probability of at least one collision is approximately `6e-7`; the retry path still remains mandatory and testable. `UrlService` receives the generator at construction, so unit tests force collision sequences. Direct secure-random failure injection is not implemented; an unexpected generator failure is handled by the shared sanitized `500` response path.

Alternatives:

| Alternative | Advantage | Disadvantage/failure mode | Decision |
|---|---|---|---|
| Base62 sequence | Collision-free and compact | Reveals volume and makes enumeration trivial; couples IDs to one database | Reject for baseline. |
| Hash of destination | Deterministic | Imposes deduplication, leaks equality, and still needs collision policy | Reject. |
| UUID | Built-in and highly unique | Long, poor short-link ergonomics | Reject. |
| Distributed range/ID service | Scales writers | New infrastructure and availability dependency | Production-only if justified. |

### 7.2 Atomic redirect accounting

Use one prepared statement:

```sql
UPDATE url_mappings
SET click_count = click_count + 1
WHERE short_code = ?
  AND (expires_at IS NULL OR expires_at > statement_timestamp())
RETURNING original_url;
```

The row update is atomic and avoids a read-modify-write race. A returned row supplies the destination for the subsequent `302`, which is sent only after the statement commits. No returned row can mean that the code is absent or expired; the repository performs a second existence check for an expired row so the service returns `410` for expiration and `404` otherwise. No baseline API deletes links or changes their expiration concurrently.

This chooses consistency over redirect availability: a failed counter update blocks redirect. The alternative—redirect first and update best-effort—keeps links available during an analytics outage but can lose increments and fails the simplest interpretation of URL-03. A durable event queue could separate these concerns at scale, but it is unjustified in this prototype.

PostgreSQL serializes concurrent updates to the same row. Under `READ COMMITTED` each waiting update increments the committed value. Spring JDBC returns the destination after the autocommitted statement completes. A hot code can saturate the row lock or the connection pool, so bounded waits matter even on a local instance.

## 8. Reliability and failure behavior

| Failure | Required behavior |
|---|---|
| Invalid configuration | Refuse startup with a sanitized diagnostic. |
| Database open or migration failure | Refuse startup; do not listen with an unknown schema. |
| Malformed/oversized request | Stop reading at the limit and return the defined client error. |
| One to four code collisions | Retry only the conflicting insert. |
| Fifth code collision | Return controlled `503`; do not loop indefinitely. |
| RNG failure | Return controlled `500`; record request ID and internal error class. |
| PostgreSQL pool, statement or lock timeout | Return `503` with a sanitized error. |
| Counter update failure | Return `503` without redirect. |
| Client disconnect after count commit | Count remains; log only aggregate outcome, not destination or visitor data. |
| Process termination | Stop accepting new connections, drain briefly, close the JDBC pool, then exit. |
| Service process crash | Committed mappings remain in PostgreSQL. Restart against the same database to verify. |

The server should configure bounded request-header, headers, request, keep-alive, and graceful-shutdown timeouts. A process supervisor, backup automation, and zero-downtime restart are not part of the prototype.

## 9. Security and privacy

Prototype controls:

- Parse and permit only absolute HTTP/HTTPS destinations.
- Reject credentials, control characters, and excessive values.
- Never fetch the destination, eliminating application-level destination SSRF.
- Use prepared statements and a database uniqueness constraint.
- Use cryptographic random codes rather than enumerable sequential IDs.
- Use a configured public base URL rather than untrusted proxy/host headers.
- Apply body and timeout limits and sanitize errors.
- Default to loopback binding and do not enable CORS.
- Log timestamp, request ID, route class, status, latency, and error class; do not log request bodies, full destination URLs, IP addresses, user agents, or query strings.
- Keep PostgreSQL data, run artifacts, and credentials outside Git with restrictive local permissions.

Known limitations:

- A URL shortener is an open redirect by design and can be used for phishing or malicious destinations.
- Syntax validation is not reputation or safety validation.
- Localhost and private-network destinations may be stored because the server never connects to them. Incomplete IP blocklists would not solve open-redirect abuse and would introduce DNS-rebinding complexity.
- Analytics is public and unauthenticated.
- There is no rate limiting, takedown workflow, malware/reputation service, TLS, audit-grade access control, or denial-of-service protection.

These limitations make public or production deployment explicitly unsafe without additional controls.

### 9.1 Approved security demonstration

Baseline behavior stays unauthenticated and unthrottled. The reviewer selected a creation-only rate limit for the security scenario on 2026-12-04. The demo uses an opt-in `security-demo` profile and a single process-wide fixed window of ten creation attempts per minute. It checks requests before parsing their bodies. Excess attempts receive `429` with the standard JSON error shape and a `Retry-After` header. Redirect and analytics behavior remain the same.

An in-memory counter is sufficient for a loopback demo. It avoids storing client identifiers and resets on process restart. It can allow a burst across a window boundary and shares one quota across local callers. Per-caller or distributed quotas would require an identity policy or shared state and belong to a future public service.

## 10. Observability

Emit one-line structured JSON logs to standard output. Minimum fields are `timestamp`, `level`, `requestId`, `method`, `route`, `status`, `durationMs`, and a bounded `errorClass` when applicable. Do not log short-link query strings or destination values.

Useful local counters include request totals by route/status, create failures by error class, redirect commit latency, PostgreSQL timeout failures, and collision retries. The prototype may derive these from test/run evidence. Production can expose metrics and tracing through approved infrastructure.

## 11. Test strategy and acceptance mapping

Tests use JUnit 5, Maven Surefire/Failsafe, an ephemeral HTTP port, and a disposable PostgreSQL database. Run unit tests with `mvn test` and run the complete suite with `mvn verify` against the configured test database. The complete suite requires a real PostgreSQL connection.

The implemented suite recorded for this revision contains 19 unit tests and 9 PostgreSQL-backed integration tests, with zero failures, errors, or skips. The table below describes implemented evidence rather than planned coverage.

| Requirement | Implemented deterministic evidence |
|---|---|
| URL-01 | Create valid HTTP and HTTPS links; assert status, response contract, Base62 length, configured base URL, and independent codes for duplicate destinations. |
| URL-02 | Known code returns exact `302` and `Location`; unknown, malformed, and extra-segment paths return `404`; query input is not appended. |
| URL-03 | Issue at least 100 concurrent GETs; assert every successful response is `302` and the final count equals the successful-response count; analytics reads do not increment. |
| URL-04 | Create and click, restart the application against the same PostgreSQL database, and verify mapping and count. |
| URL-05 | Cover missing/null/non-string values, whitespace, control characters, relative URL, unsupported scheme, malformed URL, credentials, over-limit URL, malformed JSON, wrong media type, and oversized body. A trap server confirms create never fetches the destination. |
| URL-06 | Force a collision before success and five collisions before exhaustion; rely on the PostgreSQL primary key for uniqueness; hold a row lock to verify a counter timeout returns sanitized `503` without a redirect. |

The brownfield integration evidence seeds V1 data, injects a deliberately failing V2 and verifies transactional rollback, then applies the approved V2 and verifies the legacy destination and count through HTTP. The suite also verifies expired-link behavior, invalid expiration, and the unchanged no-expiration response shape.

Direct HTTP evidence for create-path storage failure and secure-random failure, Flyway checksum-tampering coverage, and an explicit graceful-shutdown test are deferred. The shared handlers and startup configuration implement the intended behavior, but this revision does not claim dedicated tests for those cases. Mockito is used narrowly for service collaborators; an ORM, property-test framework, load-test cluster, browser suite, or broader mock-heavy test layer is not warranted for these acceptance criteria.

## 12. Significant architecture decisions

| ID | Decision and rationale | Advantages | Disadvantages and failure scenarios |
|---|---|---|---|
| S-01 | Use Java 21, Spring Boot and Maven for the service. | Framework-supported HTTP, JDBC, and testing with pinned dependencies. | Initial dependency downloads and a second runtime alongside the coordinator. |
| S-02 | Use local PostgreSQL via Spring JDBC. | Durable storage, row-level locking and native `RETURNING`. | Requires a running database, and its outages affect service availability. |
| S-03 | Use ten secure random Base62 characters. | Compact, hard to enumerate, negligible collision risk at prototype scale. | Must still handle collisions; case-sensitive codes can be mistyped. |
| S-04 | Count before redirect. | No lost committed increments; clear acceptance semantics. | Database outage makes redirects unavailable; post-commit network loss can overstate completed navigation. |
| S-05 | Normalize and reject embedded credentials. | Safe header value, consistent storage, avoids storing obvious secrets. | Returned URL may not be byte-for-byte identical to input; narrows accepted HTTP/HTTPS URLs. |
| S-06 | Use Flyway for versioned SQL. | Makes the required expiration change reviewable and repeatable. | Adds a dependency and rejects changed migration checksums at startup. |
| S-07 | Always create a new code. | No ownership/canonicalization policy and straightforward concurrency. | Retried client requests create duplicates; no idempotency guarantee. |
| S-08 | Keep analytics public only locally. | Meets the proposed API without adding auth. | Leaks aggregate popularity if exposed publicly. |

### Alternatives not selected

- **Node and SQLite:** lower setup cost, with different write concurrency behavior and no coverage of the approved PostgreSQL stack.
- **Spring Data JPA:** useful for richer domain models, but a single mapping table and atomic update fit Spring JDBC directly.
- **Gradle:** also supports Spring Boot builds, but Maven is the reviewer-selected build tool.
- **In-memory map:** simplest code but directly fails durable storage and restart acceptance.

## 13. Prototype versus production evolution

| Concern | Prototype | Production direction when justified by evidence |
|---|---|---|
| Database | Local PostgreSQL, small pool and Flyway migrations | Managed or operated PostgreSQL with backups, monitoring, access separation, and restore drills. |
| Availability | Local process; database failure blocks redirect | Multiple stateless service instances, load balancer, TLS, health probes, and defined SLOs. |
| Read scale | Direct primary-key lookup | Add a cache only after measured database lookup pressure. |
| Hot-link analytics | Atomic row update | Batched, sharded, or event-based counting with an explicitly eventual consistency contract. |
| Abuse | Loopback-only warning | Auth, quotas, distributed rate limits, reputation checks, reports/takedowns, and policy. |
| Operations | Structured stdout logs | Centralized logs, metrics, traces, alerts, retention, and incident runbooks. |
| Audit/security | Local filesystem controls | Managed secrets, RBAC, TLS, dependency/SAST scanning, and formal threat review. |

Redis, Kafka, Kubernetes, a CDN, and microservices are not default next steps. Each requires a measured bottleneck or operational requirement.

## 14. Human decision record

On 2026-12-04 the human reviewer approved both designs, selected Maven and PostgreSQL for the URL service, confirmed authentication is outside the baseline and selected the creation-only rate limit for the security demonstration.

Material future changes and release decisions use the scope-specific gates described in `ORCHESTRATION.md`.
