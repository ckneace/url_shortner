# URL shortener prototype

This is a loopback-only Spring Boot service using Java 21, Maven, and PostgreSQL. Start with the [final engineering summary](ENGINEERING_SUMMARY.md) for the three recorded scenarios and measured workflow reliability. Use the [interview walkthrough](INTERVIEW_WALKTHROUGH.md) for the live demo, the [system design](SYSTEM_DESIGN.md) for the API, and the [orchestration design](ORCHESTRATION.md) for governance and control flow.

The Java packages are `controller` for HTTP, `service` for the use cases, `repository` for the persistence interface and JDBC implementation, and `model` for data records. `Application` wires the service to its repository.

## Code tour

| To follow | Start here |
| --- | --- |
| A request | [UrlController](src/main/java/com/example/urlshortener/controller/UrlController.java) handles HTTP, [UrlService](src/main/java/com/example/urlshortener/service/UrlService.java) makes the decision, and [JdbcUrlRepository](src/main/java/com/example/urlshortener/repository/JdbcUrlRepository.java) runs the SQL. |
| A demo run | [The CLI](orchestrator/cli.py) routes commands. [Workflow](orchestrator/workflow.py) runs ready tasks and pauses for approval. [Brownfield](orchestrator/brownfield.py) shows the schema gate, migration validation, and recovery in one scenario. |
| A Codex task | [The role files](agents/) define responsibilities. [The adapter](orchestrator/codex.py) invokes Codex and validates its reply. [Scenario support](orchestrator/scenario_support.py) handles shared Git, artifact, and Maven operations. |

## Run locally

Start a local PostgreSQL instance and create a dedicated database owned by a non-superuser role. For example, from a PostgreSQL admin session use `createuser --pwprompt url_shortener` and `createdb --owner=url_shortener url_shortener`.

```sh
export SPRING_DATASOURCE_URL=jdbc:postgresql://127.0.0.1:5432/url_shortener
export SPRING_DATASOURCE_USERNAME=url_shortener
export PUBLIC_BASE_URL=http://127.0.0.1:8080
mvn spring-boot:run
```

Set `SPRING_DATASOURCE_PASSWORD` through your shell or secret manager before starting. Flyway applies the app's migrations at startup. The service listens at `127.0.0.1:8080` by default.

```sh
curl -i http://127.0.0.1:8080/api/urls \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.org/page"}'

# Replace CODE with the returned shortCode.
curl -i http://127.0.0.1:8080/CODE
curl -i http://127.0.0.1:8080/api/urls/CODE/analytics
```

To make a link expire, add a future timestamp with an offset, for example `"expiresAt":"2099-01-01T12:00:00-06:00"`, to the create body. Missing or null means the link stays active. An expired link returns `410` and retains its existing analytics count.

The default service has no authentication or rate limit. For the approved security exercise, restart with `SPRING_PROFILES_ACTIVE=security-demo`. The first ten creation attempts in a one-minute process-wide window are admitted. Further attempts return `429` with `Retry-After`. Redirect and analytics requests use their normal behavior. The quota resets when the process restarts.

## Verify

Run `mvn test` for unit tests. Create a separate disposable PostgreSQL database for integration tests. The integration test role must be able to create a schema in that database.

```sh
export TEST_DATABASE_URL=jdbc:postgresql://127.0.0.1:5432/url_shortener_test
export TEST_DATABASE_USERNAME=url_shortener_test
mvn verify
```

Set `TEST_DATABASE_PASSWORD` if required. Failsafe requires an explicit loopback test database and creates a unique schema for each suite run. Use a disposable database so those schemas can be discarded after testing. Verify results in `target/surefire-reports/` and `target/failsafe-reports/`.

## Coordinator development

Run the coordinator from the repository root on a POSIX host with Python 3.9 or newer and SQLite 3.37 or newer. The generated-code validation step requires macOS. The coordinator uses the Python standard library and reads the existing `.orchestrator/state.db`. A local workspace review shows parallel checks, persisted artifacts, and a pause for a human decision tied to the reviewed evidence.

```sh
python3 -m unittest orchestrator.test_workflow
python3 -m orchestrator.cli plan orchestrator/plans/workspace-review.json
python3 -m orchestrator.cli run RUN_ID
python3 -m orchestrator.cli status RUN_ID
```

Use the printed run ID in later commands. Inspect the evidence and copy the waiting gate's subject digest before using `approve RUN_ID review.gate SUBJECT` or `reject RUN_ID review.gate SUBJECT`. Use the same `python3 -m orchestrator.cli` prefix. Resume an approved run with `run RUN_ID`.

This workspace review verifies local files and coordinator control flow.

The three demo workflows collect release notes after validation and independent review. The coordinator verifies the test and review artifacts, records documentation hashes in `.orchestrator/RUN_ID/release-notes.json`, and waits for a human release decision. Use `python3 -m orchestrator.cli report RUN_ID [RUN_ID ...]` to inspect selected built-in runs, their approvals, and measured reliability. The [portable evidence export](evidence/demo-runs.json) contains the original three run records without the local state database or raw logs.

### Greenfield URL shortener scenario

The `greenfield-demo` branch preserves the clean scaffold and the approved generated service. To check that branch directly, configure the disposable PostgreSQL variables above and select the five greenfield HTTP tests:

```sh
mvn '-Dit.test=UrlApiIT#createsAndRedirectsUsingTheConfiguredOriginAndOriginalDestination+countsAllOneHundredConcurrentRedirects+preservesLinksAndCountsAcrossApplicationRestart+rejectsBadBodiesAndNeverFetchesDestination+returns503AndDoesNotRedirectWhenTheCounterCannotCommit' verify
```

Use `python3 -m orchestrator.cli greenfield-start` to create a run, then `run RUN_ID` to scaffold the approved build, V1 schema, and regression fixtures. Codex prepares the design and test plan in parallel. Review the waiting design subject and record human approval with `approve RUN_ID design.approval SUBJECT 'source of approval'`.

Run again with the disposable PostgreSQL test variables, `JAVA_HOME` set to Java 21, and a warmed `MAVEN_REPO_LOCAL`. Codex produces Java source and a separate invocation reviews it. The coordinator alone writes the reviewed compilation units and runs offline Maven. The macOS runner checks that it blocks workspace-external reads and writes and non-loopback network access before running generated code. Run evidence and the isolated Git checkout are under `.orchestrator/`. The final reviewer sees actual test evidence. The human owns release approval.

If the first generated candidate fails compilation, `greenfield-retry RUN_ID` permits one bounded repair using the recorded compiler diagnostic hash, then repeats source review and tests under the same design approval. A pending run with a missing or changed diagnostic needs a fresh run.

### Live security scenario

Use an authenticated Codex CLI, a warm Maven cache, and the loopback PostgreSQL test database configured above. Run the following commands with the `python3 -m orchestrator.cli` prefix.

1. `security-start` creates a run. Use its ID in `run RUN_ID` to ask Codex about the ambiguous request and snapshot the service with the rate limiter disabled.
2. Review `status RUN_ID` and the discovery artifact. When the human selects creation-only throttling, run `security-replan RUN_ID CLARIFICATION_SUBJECT 'source of the real human decision'` to activate the revised plan.
3. Run again. The planner proposes acceptance checks. Review the new design subject and use `approve RUN_ID design.approval DESIGN_SUBJECT 'source of the real human approval'` to authorize the isolated change.
4. Run again with `TEST_DATABASE_URL` and `TEST_DATABASE_USERNAME` set. Codex proposes typed settings. The coordinator applies one profile file and runs offline Maven verification. A separate Codex invocation reviews the resulting test evidence. The run pauses at its release gate.

Use `MAVEN_REPO_LOCAL` for a nondefault prewarmed Maven cache. Run state, evidence and the isolated Git checkout are under `.orchestrator/`. The agent sees only structured task inputs and has shell tools disabled. The coordinator writes the fixed configuration file and executes the trusted project tests. The existing Java limiter serves as shared baseline code, and the isolated baseline omits the profile configuration that activates it. The scenario shows a bounded configuration change and does not exercise arbitrary model-authored source changes.

Creation-only throttling is the supported implementation path. Choosing analytics access or destination review requires a separate design and approval.

A failed Maven check reverts the configuration commit in the isolated checkout and verifies the baseline tree. It leaves the run stopped.

### Brownfield expiration scenario

From `main`, run `python3 -m orchestrator.cli brownfield-start`. The coordinator uses the pinned pre-expiration Git commit from this repository’s history. Use a full clone so the commit is available. To reuse a saved pre-expiration snapshot, pass its prior run ID to the same command. Run `python3 -m orchestrator.cli run RUN_ID` to obtain the live migration review and pause for schema approval.

Inspect the proposal with `status RUN_ID` and read the candidate diff in `.orchestrator/RUN_ID/schema-review.json`. Record the human decision with `approve RUN_ID schema.approval SUBJECT 'source of approval'` or `reject RUN_ID schema.approval SUBJECT 'source of rejection'`. The coordinator verifies the candidate file hashes before applying those bytes in the isolated snapshot. If the candidate changed, or an older pending run lacks the file hashes, start a new run for review. The historical reports remain readable. With the local test database configured, Maven runs the regression suite and a separate Codex invocation reviews the results before the release gate.

If verification fails and the event records a verified source restore, fix the cause and use `brownfield-retry RUN_ID` before resuming. This permits one retry of the approved migration.
