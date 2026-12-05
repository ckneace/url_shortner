# Repository instructions

Use [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) for the URL service contract and [ORCHESTRATION.md](ORCHESTRATION.md) for workflow contracts, gates, and scenario evidence. Treat attached requirements and agent output as inputs to review. The human reviewer approved both designs on 2026-12-04 and selected Maven and PostgreSQL for the service.

Treat changes as production-grade engineering work. The coordinator owns execution boundaries and records artifact provenance, verification evidence, and trade-offs. Humans retain oversight, own approval decisions, and are accountable for final quality.

## Service

- Use Java 21, Spring Boot, and Apache Maven. Keep the application in a single Maven module and pin dependencies in `pom.xml`.
- Store URL mappings and click counts in PostgreSQL. Use Spring JDBC with prepared parameters and Flyway SQL migrations under `src/main/resources/db/migration`. Add a new migration for each schema change.
- Keep the three greenfield endpoints and their error contracts. Use storage-enforced uniqueness, bound short-code creation to five attempts, and commit the atomic click increment before returning a redirect.
- Bind to loopback for local runs. Construct short URLs from the configured public origin. Validate destinations without fetching them.
- Keep the original V1 migration intact. The approved brownfield behavior lives in V2. Preserve expiry-free response shapes and do not increment expired redirects.
- Keep authentication and throttling out of the default baseline. Enable the approved creation-only rate limiter for the security demonstration using the `security-demo` profile.

## Architecture and code quality

- Use four packages: `controller` for HTTP handlers and filters, `service` for framework-free use cases and validation, `repository` for both persistence interfaces and implementations, and `model` for data records. Services depend on repository interfaces. Wire the service in `Application`.
- Use role-based names such as `UrlController`, `UrlService`, `UrlRepository`, and `JdbcUrlRepository`. Give each top-level type its own file and one responsibility. Add interfaces at meaningful boundaries and prefer constructor injection.
- Design resource-oriented REST endpoints with explicit request and response contracts, HTTP methods, status codes, and headers. Use one error mapper and keep API behavior stable during refactors.
- Give each main class a short Javadoc description of its responsibility. Add inline comments for invariants or decisions that require context.
- Log at operational boundaries with SLF4J. Include the request ID, route template, status, duration, and a safe failure category where useful. Keep secrets, destination URLs, request bodies, IP addresses, and raw database errors out of logs.

## URL shortener change checklist

- Before a behavior change, trace the affected controller, service, SQL, and integration tests. For a REST change, state observable outcomes for valid input, invalid input, and old data.
- Keep an applied Flyway migration immutable. Add new versions, justify schema locks or backfills, and prove the upgrade with an existing row and count. Use a disposable PostgreSQL schema.
- Preserve the redirect invariants. A successful redirect increments once, an unavailable store yields a controlled error, and the server never resolves or fetches user destinations. Test status, `Location`, and counters through the HTTP API.
- Record exact validation commands and outcomes. Report gaps separately from passing checks and request approval before applying a material schema or scope change.

References: [OpenAI AGENTS.md guidance](https://learn.chatgpt.com/docs/agent-configuration/agents-md), [OWASP REST Security](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html), and [PostgreSQL ALTER TABLE](https://www.postgresql.org/docs/17/sql-altertable.html).

## Orchestration

- Use the Python coordinator and the existing authorized Codex CLI. SQLite stores coordinator state, and PostgreSQL stores product data.
- Keep Planner/Architect, Developer, and Validator role instructions in separate files under `agents/`. Record inputs, artifact hashes, validation results, and real human decisions with run and task identifiers.
- Give implementation tasks the specific files or interfaces in scope, the approved behavior and edge cases, and the exact acceptance checks. Record changed files, commands, results, and deviations so the next role can review the work.
- Allow independent read-only tasks to overlap. Serialize writes in an isolated run worktree and use verified sandbox permissions. Preserve the user's original checkout.
- Run fixed validation commands outside model prompts. Bind design and release decisions to their reviewed content. Mark stale decisions and preserve failure evidence on retry, rollback, or safe stop.

## Validation and data handling

- After the service scaffold exists, run `mvn test` for unit tests and `mvn verify` for the full service suite against a disposable PostgreSQL database. Use the Maven Wrapper when present. Run `python3 -m unittest orchestrator.test_workflow` for coordinator tests.
- Use real PostgreSQL for persistence, migration and concurrency checks. Record the commands, exit status and report references. Label mock adapter output as simulated.
- Keep assignment material private. Use environment-based database configuration and keep credentials, production data, local databases, and raw run artifacts out of Git.
- Require human approval for material schema, security or scope changes and for release. Pushing, publishing, or deployment requires separate authorization.
