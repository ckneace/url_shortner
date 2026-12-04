# Agentic Engineering Orchestration Design

- **Status:** Approved by the human reviewer with the Maven and PostgreSQL amendment
- **Revision:** 3
- **Date:** 2026-12-04
- **Related design:** `SYSTEM_DESIGN.md`
- **Repository state at review:** empty `main` branch with no commits
- **Primary objective:** demonstrate controlled, observable, real-agent engineering execution without building a general-purpose agent platform

## 1. Design summary

Build a small deterministic Node.js coordinator around the installed Codex CLI. The coordinator, not an agent, owns the task graph, lifecycle state, permissions, approval gates, validation, retries, rollback/safe stop, replanning, and metrics. Codex supplies bounded role-based engineering work through one adapter. A fake adapter exists only for deterministic coordinator tests and can never count as live execution evidence.

The minimum actors are:

1. **Planner/Architect agent profile** — normalizes requirements, records ambiguity and decisions, and produces or revises designs and plans.
2. **Developer agent profile** — changes only the approved scope in an isolated run worktree.
3. **Validator/Release Reviewer agent profile** — independently reviews evidence and risks in a fresh context; it cannot approve release.
4. **Human approver** — selects ambiguous scope and approves exact design and release revisions.

The coordinator is software, not a fourth agent. Documentation is a task, not a documentation agent. Separate planner and architect profiles can be introduced if real runs show excessive context or weak separation, but four persistent agents are unnecessary for this prototype.

## 2. Verified environment and capability boundary

### 2.1 Observed locally

| Capability | Observation |
|---|---|
| Codex CLI | `0.173.0-alpha.4.1` installed. |
| Authentication | `codex login status` reported authenticated through ChatGPT. No credential value was read or recorded. |
| Live invocation | A read-only, ephemeral `codex exec --json` smoke run completed with exit code 0 and returned the expected JSONL agent event. |
| CLI controls | Installed help exposes read-only/workspace-write sandboxes, JSONL events, JSON Schema output, working-directory selection, ephemeral runs, resume/fork, and managed worktrees. |
| Host access | In the managed development environment, the CLI needed permission to access its own state under the user's Codex directory. The inner agent still ran with `--sandbox read-only`. |
| Git | 2.54.0; target repository is valid but has no commits. |
| Runtime/store | Node 26.9.0 with built-in SQLite; SQLite CLI 3.50.6; `jq` 1.7.1. |
| Service toolchain | Java 21 is available. Maven, PostgreSQL and `psql` were absent from PATH during review. The service preflight must check the Maven entry point and reach a disposable PostgreSQL database. |

The smoke run verifies executable live-agent access and JSONL output. JSON Schema enforcement, workspace-write behavior, timeout termination, and worktree isolation remain preflight checks before the first real mutation. Capability advertised by `--help` is not treated as executed evidence.

The in-product subagents used during design are useful implementation assistance, but they are not the portable orchestration deliverable. The repository-owned coordinator must generate its own run records.

### 2.2 Credential and execution boundary

No access token belongs in a remote URL, command log, prompt, artifact, Git configuration, or repository file. Before a run, the operator must authenticate Git and Codex through the normal approved host environment or an approved secret provider; the coordinator never accepts or embeds raw credentials.

The verified nested `codex exec` smoke run required host access to Codex's own state directory. A coordinator must therefore run from a normal authenticated shell or under a narrowly approved host execution rule. It must not expect to trigger interactive privilege escalation unattended. The inner agent sandbox remains separately constrained.

`--sandbox read-only` prevents agent writes but is not assumed to confine reads to the repository. Until an isolation preflight proves a narrower boundary, unrelated secrets and internal files must be absent from the agent's environment. If policy requires repository-only read confinement, run the adapter in an isolated container/user/runner or stop; the current local adapter is insufficient by itself.

## 3. Scope and non-goals

In scope:

- A versioned machine-readable DAG with deterministic validation and scheduling.
- Sequential and bounded parallel agent/command tasks with joins.
- Durable run/task/attempt state that survives approval pauses and coordinator restarts.
- Explicit artifact, decision, and requirements lineage.
- Revision-bound human design, schema/security/scope, and release gates.
- Bounded retry, failure classification, safe stop, source rollback, and selective replanning.
- Deterministic validation outside model prompts.
- Sanitized audit events and metrics derived from actual records.
- Real greenfield, brownfield, and ambiguous-scope demonstrations.

Non-goals:

- A web UI, workflow-as-a-service, distributed workers, model router, vector database, semantic memory, message broker, or plugin marketplace.
- Autonomous approval, deployment, production access, or destructive repository/database operations.
- Parallel mutation of the same run branch in the first version.
- Tamper-proof audit, cryptographic human identity, or production database rollback.

## 4. Architecture

```text
Human reviewer
  | plan / run / approve / reject / replan / resume / report
  v
Coordinator CLI (deterministic Node process)
  |-- Graph validator and scheduler
  |-- Lifecycle and policy engine
  |-- Context/lineage builder
  |-- Retry, timeout, invalidation, and recovery logic
  |
  |----> SQLite state.db + immutable artifact files
  |----> Git workspace manager -> isolated run worktree/branch
  |----> Codex CLI adapter -> structured agent result
  `----> Command validator -> fixed allowlisted validation commands
```

### 4.1 Coordinator CLI

The first version needs only these commands:

- `preflight` — verify Git baseline, Node/SQLite, Codex invocation and sandbox behavior. For service runs, verify Java 21, Maven, the dependency cache, and a disposable PostgreSQL connection.
- `plan <scenario>` — run the fixed read-only planning bootstrap (`req.normalize`, then `plan.propose`), deterministically validate the Planner's candidate downstream DAG, and persist the merged immutable plan revision without dispatching implementation work.
- `run <run-id>` / `resume <run-id>` — acquire the run lease and dispatch eligible work.
- `status <run-id>` — show tasks, gates, failures, and current revision.
- `approve|reject <run-id> <gate> --subject <hash> --actor <label> --note <text>` — record a human decision for the exact gate dependency-closure hash; the active plan revision is recorded automatically.
- `replan <run-id> <plan-file>` — validate a proposed revision, calculate invalidation, and wait for any required renewed approval.
- `report <run-id>` — render acceptance traceability, events, metrics, and implemented/partial/simulated/not-implemented labels.

No command merges to `main`, pushes, deploys, or publishes. A release-ready result remains on a reviewable run branch until a separate human action.

### 4.2 State store

Use a coordinator-owned SQLite database at `.orchestrator/state.db`. The Spring Boot service stores links and counters in PostgreSQL. Keeping the stores independent lets the coordinator record service outages and recovery.

Minimum tables:

| Table | Purpose/key fields |
|---|---|
| `runs` | Run ID, scenario, state, active plan revision, baseline commit, timestamps. |
| `plan_revisions` | Immutable plan JSON, SHA-256, parent revision, change reason. |
| `tasks` | Task definition, state, input fingerprint, mutation group, active revision. |
| `dependencies` | Directed edges for each plan revision. |
| `attempts` | Attempt ID/number, adapter, start/end, process exit, error class, timing. |
| `artifacts` | Relative path, SHA-256, media/schema type, producer attempt, revision. |
| `decisions` | Requirement/design decision ID, revision, value, rationale, source evidence. |
| `approvals` | Gate, decision, actor label, plan revision, bound subject hash, timestamp, note. |
| `validation_results` | Validator ID, input artifact/commit, command/evidence reference, outcome. |
| `events` | Monotonic ID, run/task/attempt IDs, type, timestamp, sanitized metadata. |

State transitions and their event records commit in the same transaction. SQLite uses WAL and one coordinator writer. A run lease prevents two coordinator processes from dispatching the same run. A stale lease is never silently stolen: the operator verifies the recorded PID/process, then explicitly resumes recovery.

Artifacts live under `.orchestrator/runs/<run-id>/artifacts/` and are immutable by convention. The database records their digests and lineage. Local files can still be edited by someone with filesystem access, so this is auditable, not tamper-proof.

### 4.3 Codex CLI adapter

Conceptual invocation:

```text
codex exec --ephemeral --json \
  --output-schema <role-output-schema.json> \
  --sandbox <read-only|workspace-write> \
  -C <approved-checkout-or-run-worktree> -
```

The coordinator passes the prompt through standard input, captures JSONL, exit code, duration, thread ID when emitted, final structured output, and bounded stdout/stderr artifacts. It never enables `--dangerously-bypass-approvals-and-sandbox`.

Analysis and validation-review tasks use the read-only sandbox. A developer task uses workspace-write only inside the coordinator-owned run worktree. Host permission to access Codex authentication/state is separate from the inner agent's repository permissions and must be documented by `preflight`.

The adapter accepts only a schema-valid final result containing task status, artifact references, decisions/risks, and a concise summary. Agent-proposed shell strings are data, not executable commands.

### 4.4 Command validator

Deterministic commands are checked into coordinator configuration and selected by a fixed `commandId`. An agent cannot invent or interpolate a shell command. Initial allowlist:

- `mvn -B -o test` for service unit tests and `mvn -B -o verify` for complete service verification, using a pinned Maven entry point and reviewed test configuration
- `node --test` for coordinator tests
- `node --check <approved JavaScript file>`
- `git diff --check`
- `git status --porcelain`
- repository-owned smoke-test entry points whose exact argument vectors are reviewed and committed

The executor uses argument arrays, a fixed working directory, a minimal environment, bounded output, a process-group timeout and recorded exit status. A preflight-verified sandbox confines reads, writes and network access for agent-authored test code. The isolated run worktree and a fresh temporary directory are writable. Service integration tests may open loopback HTTP and connect to the dedicated local PostgreSQL test endpoint. Dependency resolution is an explicit operator setup step against the approved artifact repository, so normal Maven validation can run offline. If the sandbox cannot enforce the required access, the run stops at preflight and records the gap. Validators check expected reports and API assertions alongside the command exit code.

### 4.5 Git workspace manager

Before any workflow run:

1. Require a clean repository and recorded baseline commit.
2. Create one coordinator-owned branch and worktree in a sibling workspace directory, not inside the user's active checkout.
3. Record the baseline tree and commit in the run.
4. Serialize mutating tasks in mutation group `repository`.
5. Validate each candidate diff before creating a coordinator-owned task commit.

The scheduler also maintains a shared/exclusive lock per worktree revision. A mutation holds the exclusive lock. A read-only command may use a shared lock only when no writer is active, or preferably validate a separate immutable worktree pinned to the candidate commit. This prevents tests from observing a writer's partial changes.

If an uncommitted candidate fails, archive its patch and diagnostics, discard only the disposable run worktree, and recreate it at the recorded checkpoint. Never reset or clean the user's original checkout. If a coordinator-owned commit must be undone after integration, create a revert commit on the run branch and re-run the last known-good checks.

The coordinator does not merge to `main`. Final release approval means “safe for a human to review and merge,” not deployed.

Planning itself is recorded agent work, not a graph silently authored by the coordinator. The coordinator owns a minimal fixed bootstrap prefix:

1. `req.normalize` asks the Planner/Architect for normalized requirements and ambiguity.
2. `plan.propose` asks the Planner/Architect for candidate downstream task definitions, dependencies, outputs, acceptance IDs, and validators.
3. The coordinator merges the fixed prefix with the candidate nodes, rejects an invalid DAG, stores both attempts/artifacts, and activates the result as plan revision 1.

The Planner cannot activate its own plan. Replanning uses the same propose-then-validate boundary. The graph below is an example of validated Planner output after that merge, not a fabricated execution transcript.

## 5. Machine-readable graph

### 5.1 Greenfield example

```json
{
  "schemaVersion": 1,
  "scenario": "greenfield",
  "planRevision": 1,
  "maxParallel": 2,
  "tasks": [
    {
      "id": "req.normalize",
      "stage": "requirements",
      "kind": "agent",
      "role": "planner_architect",
      "dependsOn": [],
      "workspace": "read-only",
      "outputSchema": "schemas/requirements-output.schema.json",
      "expectedOutputs": ["artifacts/requirements.json"],
      "acceptanceIds": ["ENG-01"],
      "validators": ["json-schema", "acceptance-coverage"]
    },
    {
      "id": "plan.propose",
      "stage": "requirements",
      "kind": "agent",
      "role": "planner_architect",
      "dependsOn": ["req.normalize"],
      "workspace": "read-only",
      "outputSchema": "schemas/plan-proposal-output.schema.json",
      "expectedOutputs": ["artifacts/candidate-plan.json"],
      "acceptanceIds": ["ENG-02", "ORC-01"],
      "validators": ["json-schema", "graph-schema"]
    },
    {
      "id": "design.system",
      "stage": "design",
      "kind": "agent",
      "role": "planner_architect",
      "dependsOn": ["plan.propose"],
      "workspace": "read-only",
      "outputSchema": "schemas/design-output.schema.json",
      "expectedOutputs": ["artifacts/system-design.json"],
      "acceptanceIds": ["URL-01", "URL-02", "URL-03", "URL-04", "URL-05", "URL-06", "ENG-06"],
      "validators": ["json-schema", "decision-lineage"]
    },
    {
      "id": "design.tests",
      "stage": "design",
      "kind": "agent",
      "role": "validator",
      "dependsOn": ["plan.propose"],
      "workspace": "read-only",
      "outputSchema": "schemas/test-plan-output.schema.json",
      "expectedOutputs": ["artifacts/test-plan.json"],
      "acceptanceIds": ["URL-01", "URL-02", "URL-03", "URL-04", "URL-05", "URL-06", "ENG-06"],
      "validators": ["json-schema", "acceptance-coverage"]
    },
    {
      "id": "gate.design",
      "stage": "design",
      "kind": "approval",
      "dependsOn": ["design.system", "design.tests"],
      "gate": "design",
      "approvalSubject": "dependency-closure"
    },
    {
      "id": "impl.service",
      "stage": "implementation",
      "kind": "agent",
      "role": "developer",
      "dependsOn": ["gate.design"],
      "workspace": "workspace-write",
      "outputSchema": "schemas/change-task-output.schema.json",
      "mutationGroup": "repository",
      "allowedPaths": ["pom.xml", "src/**"],
      "expectedOutputs": ["pom.xml", "src/main/java/com/example/urlshortener/Application.java", "src/main/resources/db/migration/V1__create_url_mappings.sql", "src/test/java/com/example/urlshortener/service/UrlServiceTest.java", "src/test/java/com/example/urlshortener/UrlApiIT.java"],
      "acceptanceIds": ["URL-01", "URL-02", "URL-03", "URL-04", "URL-05", "URL-06", "ENG-05"],
      "retry": {"maxAttempts": 2, "timeoutSeconds": 900},
      "validators": ["schema-valid-result", "allowed-diff", "artifact-exists"]
    },
    {
      "id": "validate.service",
      "stage": "testing",
      "kind": "command",
      "dependsOn": ["impl.service"],
      "commandId": "service-tests",
      "workspace": "read-only",
      "expectedOutputs": ["artifacts/service-test-report.json"],
      "acceptanceIds": ["URL-01", "URL-02", "URL-03", "URL-04", "URL-05", "URL-06", "ENG-06"],
      "validators": ["exit-zero", "url-acceptance-evidence"]
    },
    {
      "id": "docs.setup",
      "stage": "documentation",
      "kind": "agent",
      "role": "developer",
      "dependsOn": ["validate.service"],
      "workspace": "workspace-write",
      "outputSchema": "schemas/change-task-output.schema.json",
      "mutationGroup": "repository",
      "allowedPaths": ["README.md"],
      "expectedOutputs": ["README.md"],
      "acceptanceIds": ["ENG-05", "ENG-08"],
      "validators": ["allowed-diff", "setup-commands-present"]
    },
    {
      "id": "validate.final",
      "stage": "testing",
      "kind": "command",
      "dependsOn": ["validate.service", "docs.setup"],
      "commandId": "full-validation",
      "workspace": "read-only",
      "expectedOutputs": ["artifacts/final-validation-report.json"],
      "acceptanceIds": ["URL-01", "URL-02", "URL-03", "URL-04", "URL-05", "URL-06", "ENG-06"],
      "validators": ["exit-zero", "requirements-trace"]
    },
    {
      "id": "review.release",
      "stage": "release",
      "kind": "agent",
      "role": "validator",
      "dependsOn": ["validate.final"],
      "workspace": "read-only",
      "outputSchema": "schemas/release-review.schema.json",
      "expectedOutputs": ["artifacts/release-review.json"],
      "acceptanceIds": ["ENG-08"],
      "validators": ["json-schema", "evidence-references"]
    },
    {
      "id": "gate.release",
      "stage": "release",
      "kind": "approval",
      "dependsOn": ["review.release"],
      "gate": "release",
      "approvalSubject": "dependency-closure"
    }
  ]
}
```

After the recorded planning bootstrap succeeds and the candidate DAG is activated, `design.system` and `design.tests` become eligible together and should overlap. `gate.design` waits for both. `docs.setup` waits for the first service test pass, and every writer takes the exclusive workspace lock; final validation runs against the resulting immutable commit. This demonstrates genuine agent planning and parallel scheduling without creating avoidable worktree races.

### 5.2 Graph validation

Before a run is created, reject:

- unsupported schema versions;
- duplicate/empty task IDs;
- unknown, duplicate, or self dependencies;
- cycles, detected with Kahn's algorithm;
- unknown roles, stages, kinds, validators, commands, or permission profiles;
- an approval without a deterministic dependency-closure subject hash;
- an agent task without an output schema;
- a mutation task without a mutation group and allowed path scope;
- an executable task without expected outputs and acceptance IDs;
- a task output path outside the artifact store or run worktree;
- retry limits above coordinator policy.

The validated canonical JSON and SHA-256 become the immutable plan revision.

## 6. Lifecycle and dispatch

Task states:

```text
PLANNED -> READY -> RUNNING -> SUCCEEDED
                       |----> RETRY_PENDING -> READY
                       |----> FAILED
                       `----> SAFE_STOPPED

PLANNED / SUCCEEDED -> INVALIDATED
FAILED -> ROLLED_BACK (only after verified source restoration)
pending states -> CANCELLED
approval tasks: WAITING_APPROVAL -> APPROVED | REJECTED | STALE
```

Run states:

```text
DRAFT
  -> WAITING_DESIGN_APPROVAL
  -> EXECUTING
  -> VALIDATING
  -> WAITING_RELEASE_APPROVAL
  -> RELEASE_READY

Any active state -> FAILED | SAFE_STOPPED
```

A task is eligible only when:

- every dependency has a valid succeeded/approved result for its current inputs; an unchanged result may be carried forward from a prior plan revision;
- all required artifacts exist and match their stored hashes;
- the recorded task input fingerprint matches the recomputed fingerprint for the current inputs;
- no conflicting mutation group or shared/exclusive workspace lock is active;
- the permission profile, role, command, and output contract are allowed;
- attempt and wall-clock budgets remain; and
- the run is not stopped, failed, waiting on a gate, or leased by another coordinator.

On coordinator restart, an attempt left `RUNNING` without a live process becomes `INTERRUPTED`. Only a task declared safe and idempotent may enter `RETRY_PENDING`; ambiguous mutation state triggers safe stop and inspection.

## 7. Context, state, and decision lineage

The coordinator, not conversation memory, is authoritative. A task input fingerprint hashes:

```text
canonical task definition
+ relevant requirement/decision revisions
+ upstream artifact hashes
+ role prompt version
+ baseline commit and the task's approved path-scoped workspace-input hashes
```

Downstream agents receive only the normalized requirements relevant to their task, accepted decisions, named upstream artifacts with hashes, the allowed file scope, and exact output contract. A repair attempt additionally receives the prior attempt reference and deterministic validation failure. The entire chat transcript or repository is not dumped into every prompt.

Every decision has a stable ID, revision, value, rationale, source requirement, authoring task, and status (`proposed`, `approved`, `superseded`, or `rejected`). This supports traceability without a vector database or agent “memory” service.

## 8. Human gates and controlled autonomy

Required gates:

- Initial URL/API/schema/security and orchestration design.
- Any later material schema, security, external-service, provider, permission, or scope change.
- The ambiguous-security scenario's clarified requirement.
- Final release readiness.

An approval binds to a gate-specific subject hash: the canonical gate definition plus its transitive dependency task definitions, accepted decision revisions, and reviewed artifact hashes. A changed input inside that dependency closure makes the approval `STALE`; an unrelated plan change does not. A rejection records a reason, blocks descendants, and requires a new plan/design revision. Agents cannot emit approval events or call the approval command from inside a task.

Prototype limitation: `--actor` is a local label and the SQLite row is editable by someone with filesystem access. Production needs authenticated identities, authorization/RBAC, signed approvals, and an external tamper-evident audit service.

## 9. Validation and acceptance evidence

Agent prose never marks a task complete on its own. Completion requires all declared validators:

- output parses and conforms to the task's JSON Schema;
- referenced artifacts exist, are inside approved roots, are regular files, and match recorded hashes;
- symlinks do not escape the worktree;
- the Git diff stays within allowed paths, contains no credential patterns, and passes `git diff --check`;
- checked-in commands execute with the exact reviewed argument vector and exit zero;
- service tests assert actual HTTP status, headers, payloads, concurrency, collision bounds, and restart durability;
- acceptance traceability associates each required ID with real evidence or an explicit `UNMET` label;
- release review cites command/attempt/artifact IDs rather than claiming success from its own assessment.

Captured stdout/stderr is bounded and stored as an artifact. The report records truncation. Secrets and full destination URLs are redacted before event metadata is persisted.

## 10. Retry, fallback, and timeout policy

Default policy: at most two attempts total per agent task, at most 15 minutes per attempt, and a run-level wall-clock budget configured by the scenario.

| Failure class | Automatic behavior |
|---|---|
| Transient CLI/process/network failure | Retry once in a fresh ephemeral agent invocation. |
| Timeout | Terminate the process group, record partial evidence, retry once only if the task is safe. |
| Malformed/schema-invalid agent result | One repair attempt with the exact schema error. |
| Narrow deterministic validation failure | One bounded repair attempt with failing evidence and allowed scope. |
| Test failure requiring design change | Do not replay; create a repair/replan proposal and require any material gate. |
| Permission denial, secret detection, invalid DAG, stale/rejected approval, unsafe action | No automatic retry; safe stop or wait for human action. |
| Ambiguous mutation outcome | Safe stop; inspect/recreate the disposable worktree before resuming. |

After exhaustion, mark the task failed, block descendants, and report the unresolved condition. A fake/mock adapter is never a runtime fallback. It is selected explicitly only in tests, labels every artifact `simulated`, and is excluded from live-run evidence and reliability metrics unless the metric is specifically a deterministic coordinator-test metric.

## 11. Rollback and safe stop

Source recovery boundary:

1. Preserve the failed diff, output, and validation evidence.
2. Stop new dispatch for the run.
3. Restore only the coordinator-owned run worktree to the recorded checkpoint by discarding/recreating that disposable worktree.
4. Verify commit/tree hash, clean status, and the last known-good smoke command.
5. Record rollback start/result events.
6. Remain `SAFE_STOPPED` unless a human authorizes a validated resume/replan.

If verification fails, mark repository state `UNCERTAIN`; never open the release gate. Never reset, clean, or rewrite the user's original checkout. Prefer a revert commit for already committed coordinator-owned changes so history remains visible.

Git rollback does not undo a database migration, network call, published artifact, or production side effect. Scenario tests use disposable local databases. The brownfield schema demonstration must use an additive migration and backup/copy of test data; production rollback requires a separate reviewed recovery plan.

## 12. Dynamic replanning

Plans are immutable revisions. A planner agent may propose a new plan, but only the deterministic coordinator validates and activates it.

On an upstream change:

1. Persist plan revision `N+1` with a parent and reason.
2. Validate the complete new graph.
3. Compare task definitions and recompute input fingerprints.
4. Mark changed/new tasks and affected descendants `INVALIDATED`.
5. Mark approvals bound to affected content `STALE`.
6. Preserve successful tasks whose definition and entire input fingerprint are unchanged.
7. Require renewed approval for schema, security, provider, permission, or scope changes.
8. Dispatch only new/invalidated work after the gate.

The ambiguous-security demonstration begins with a clarification gate and no implementation task. The human's selected scope creates requirement revision 2 and plan revision 2, proving real invalidation and selective execution rather than a retry of the same prompt.

## 13. Observability, audit, and metrics

Every event has a monotonic ID, UTC timestamp, run ID, optional task/attempt ID, event type, prior/new state when relevant, plan revision, and sanitized metadata/artifact references. Record at least:

- plan creation/activation/invalidation;
- task eligible/dispatch/start/finish/timeout;
- process exit and validation results;
- retry classification and budget;
- decision, approval, rejection, and stale approval;
- checkpoint, rollback, restoration verification, and safe stop;
- artifact hash and current Git commit;
- approval-wait and active execution durations.

Metrics are queries over actual event/state records:

| Metric | Formula |
|---|---|
| Run success rate | release-ready terminal runs / all terminal runs. |
| Task first-pass success | executable tasks succeeding on attempt 1 / executable tasks attempted. |
| Eventual task success | executable tasks succeeding within budget / executable tasks attempted. |
| Retry frequency | tasks with more than one attempt / executable tasks attempted. |
| Rollback frequency | runs with at least one rollback / runs that reached implementation. |
| MTTR | mean time from first failure to verified restoration and successful resumption, for recovered incidents only. |
| Time to containment | time from first failure to verified safe stop, reported separately; it is not repair. |
| End-to-end latency | run creation to terminal state; report wall time and active time excluding approval wait separately. |

Every metric reports numerator, denominator, and sample size. Safe-stopped but unrecovered incidents remain unresolved and are excluded from MTTR while still being counted and listed. If there is no eligible sample, report `N/A`; never invent values from a planned or simulated run. Local timestamps, actor labels, and SQLite events are not audit-grade proof, and the final summary must say so.

## 14. Required demonstration scenarios

### Current live slice

The runnable security scenario uses the existing limiter as baseline code and omits its activation file from an isolated Git snapshot. Real Codex tasks clarify scope, refine acceptance checks, propose typed settings, and review test evidence. The coordinator records the operator's decisions, builds the dependency graph from the selected scope, and writes the approved profile file. It runs Maven offline against disposable loopback PostgreSQL, then requires a release decision for that run.

In this slice, agents receive structured inputs in a scratch directory, run read-only with shell tools disabled, and produce schema-validated values. Coordinator-owned code makes the single configuration change. Tests execute trusted project source, with no executable model output. The remaining sections describe the fuller design, including source-writing agents, broader isolation, and the other scenarios.

### 14.1 Bootstrap boundary

An orchestrator cannot truthfully claim it orchestrated its own initial creation. The current Codex session may build and test the coordinator after approval, but that bootstrap is labeled separately and is not counted as one of the required live workflow scenarios. Once the coordinator passes deterministic tests and live-adapter preflight, it creates the greenfield application from the approved design.

### 14.2 Greenfield

- Commit only the approved Maven setup, V1 schema, and trusted test fixtures into an isolated checkout. The scaffold contains zero production Java files.
- Run the live design and test-planning tasks in parallel, then wait for the human design decision.
- Codex generates the service source under an explicit file allowlist. A separate reviewer checks the source for scope and risks. The coordinator owns writes and runs the pinned tests in a verified macOS sandbox against disposable PostgreSQL.
- Capture test outcomes, source and report hashes, and event timing. A separate Codex task reviews the evidence before the coordinator pauses for human release approval.

### 14.3 Brownfield expiration

- Snapshot the pre-expiration service before changing its code. The live Planner examines V1 and reviews the nullable V2 migration, then pauses for the human schema decision.
- After approval, apply only the expiration files in the isolated checkout. Existing rows keep their destination and counts. Expired redirects return `410`, and analytics remain readable.
- Maven uses disposable PostgreSQL schemas. The compatibility test seeds V1, injects and labels a failing V2, checks that its DDL rolls back, then upgrades with the actual V2 and exercises the old link through HTTP.
- Codex reviews the test evidence independently. The coordinator records the resulting release approval gate separately.

### 14.4 Ambiguous security

- Accept “make it more secure” as revision 1 and stop at a clarification gate.
- Present bounded choices. The human selected local creation-only rate limiting on 2026-12-04 and confirmed authentication remains outside the baseline.
- Record that choice as the scenario requirement revision when importing a traceable human decision into a run. Keep the recorded chat decision distinct from any approval of a future generated plan or release.
- Generate plan revision 2, invalidate affected descendants and approvals, and preserve unrelated evidence. Exercise the `security-demo` profile and verify `429`, `Retry-After`, unthrottled redirects and analytics, and the unchanged default baseline.

## 15. Acceptance mapping

| Requirement | Planned evidence |
|---|---|
| ENG-01 | Normalized requirement artifact, assumptions/ambiguity, real clarification gate. |
| ENG-02 | Validated task JSON with IDs, dependencies, outputs, validators, and success contracts. |
| ENG-03 | Brownfield inspection artifact tied to actual greenfield commit and schema. |
| ENG-04 | Executable coordinator and ORC-01–ORC-11 evidence below. |
| ENG-05 | Service code, migrations, tests, setup docs, and structured task artifacts. |
| ENG-06 | Deterministic validators, real commands/exits, risk/alternative records, fault evidence. |
| ENG-07 | Revision-bound human gates; agents cannot approve or deploy. |
| ENG-08 | Generated final report with traceability, metrics, limitations, and artifact references. |
| ORC-01 | Versioned JSON DAG plus duplicate/unknown/cycle rejection tests. |
| ORC-02 | Timeline proving two independent tasks overlap; join starts only after both succeed. |
| ORC-03 | SQLite lifecycle, eligibility rules, restart and approval-pause tests. |
| ORC-04 | Requirement/decision/artifact revisions, hashes, and input fingerprints. |
| ORC-05 | Design/release gates; rejection, stale approval, and bypass-prevention tests. |
| ORC-06 | Attempt/time budgets; transient recovery, repair, and exhaustion tests. |
| ORC-07 | Disposable worktree checkpoint, restoration verification, safe-stop/release-block test. |
| ORC-08 | Sandboxes, fixed command allowlist, diff scope, redaction/secret and no-deploy policy. |
| ORC-09 | Actual run/task/attempt/event IDs, timestamps, exits, artifact hashes, and decisions. |
| ORC-10 | Event-derived metric report with formulas, denominators, sample sizes, and `N/A`. |
| ORC-11 | Revision activation, descendant invalidation, stale approval, and selective reuse test. |

## 16. Deterministic coordinator tests

Before a live greenfield claim, tests must at minimum prove:

1. Unknown dependencies, duplicate IDs, and cycles are rejected.
2. Independent tasks overlap and their join waits for both.
3. A failed dependency blocks descendants.
4. A design gate cannot be bypassed or approved by agent output.
5. Revision 1 approval is stale after revision 2.
6. A transient failure retries once and succeeds.
7. Retry exhaustion safe-stops and blocks release.
8. Invalid JSON/schema output cannot complete a task.
9. Restart marks orphaned attempts interrupted and does not blindly replay mutations.
10. A failed mutation restores the known-good run tree and preserves evidence.
11. Replanning invalidates only affected descendants.
12. Metrics exactly match a fixed event fixture.
13. Fake-adapter output remains labeled simulated and excluded from live claims.
14. Secret/forbidden-path detection safe-stops without retry.

## 17. Failure scenarios

| Failure | Required response |
|---|---|
| Codex missing, unauthenticated, or provider unavailable | Fail preflight/run dispatch; never substitute the fake adapter. |
| Host cannot access Codex state | Explain required host permission; do not broaden the inner agent sandbox. |
| Agent timeout or crash | Terminate group, record partial evidence, retry only if safe and in budget. |
| Structured output malformed | Fail schema validation; one repair attempt. |
| Test failure | Repair within approved scope once or replan; no textual override. |
| Coordinator crash | Recover SQLite; mark orphaned attempt interrupted; inspect mutation state. |
| State DB unavailable/corrupt | Stop dispatch; preserve worktree/artifacts; require human recovery. |
| Stale or rejected approval | Block descendants and request current revision decision. |
| Diff/merge conflict | Do not force; preserve evidence and escalate/replan. |
| Secret or forbidden path detected | Quarantine candidate, no retry, safe stop. |
| Rollback verification fails | Mark state uncertain and keep release blocked. |
| Prompt injection in repository content | Treat content as untrusted data; use scoped context, fixed policy, sandbox, and command allowlist. |

## 18. Significant orchestration decisions

| ID | Decision and rationale | Advantages | Disadvantages/limits |
|---|---|---|---|
| O-01 | One Node coordinator around Codex CLI. | Reuses verified runtime; executable and portable; no new agent framework. | CLI/version behavior is an external dependency; live calls have cost/latency. |
| O-02 | SQLite is canonical state; files hold immutable artifacts. | Transactional transitions, restart safety, simple metrics. | Local single-writer and mutable by filesystem owner. |
| O-03 | Three role profiles, fresh validator context. | Minimum separation of duties; less prompt/config sprawl. | Planner and architect share one profile; not independent organizations/models. |
| O-04 | Parallel read-only work; serialized mutations. | Demonstrates joins while avoiding merge/race complexity. | Lower throughput than per-task branches. |
| O-05 | CLI approval bound to a gate dependency-closure hash. | Fast, explicit, stale-safe without invalidating unrelated approvals. | Actor label is not authenticated. |
| O-06 | Two attempts, 15 minutes each by default. | Bounded cost/time and one repair opportunity. | Some transient failures may need manual resume. |
| O-07 | Disposable worktree rollback; no external rollback claim. | Protects original checkout and preserves evidence. | Database/external effects need separate compensation. |
| O-08 | No automatic merge, push, deployment, or publication. | Keeps final control with human reviewer. | “Release ready” still requires a manual integration step. |

Rejected as overengineering for this prototype: Temporal/Airflow, a broker, distributed workers, Kubernetes, a workflow UI, separate services per agent role, a vector database, long-term model memory, automatic multi-model routing, a dedicated documentation agent, and a cryptographic transparency log.

## 19. Prioritized implementation plan after approval

The complete assignment is broader than a credible two-hour finish. The first two hours target a thin, real greenfield vertical slice, not full ORC-01–ORC-11 completion. The remainder of the day adds recovery, replanning, brownfield/ambiguous demonstrations, and hardening. Unfinished items remain explicitly `PARTIAL` or `UNMET`; they are not silently removed.

### 19.1 Initial implementation target: approximately two hours

| Time | Priority/work | Dependencies | Acceptance IDs and exit evidence |
|---|---|---|---|
| 0–15 min | Record the approved stack and baseline commit. Start Maven and local PostgreSQL setup while running adapter and sandbox preflight. | Human design approval | ENG-01/02, ORC-08; recorded baseline and preflight exits. |
| 15–50 min | Implement minimal graph validation, SQLite run/task/attempt/event state, task lifecycle, bounded parallel join, and fake adapter. | Baseline | ORC-01/02/03/09 core; graph/join/state tests. |
| 50–75 min | Add one revision-bound design gate, schema/artifact validators, fixed sandboxed command runner, and one bounded retry path. | Coordinator core | ORC-05/06/08 core; gate/retry/schema tests. |
| 75–90 min | Add the live Codex adapter and one isolated run worktree. Defer generalized rollback and selective replanning if the safety tests do not fit. | Preflight, coordinator core | ORC-04 core; ORC-07/11 may remain `PARTIAL`. |
| 90–112 min | Execute the approved greenfield implementation task and run Maven verification against a disposable PostgreSQL database. | Design gate, live adapter, Java/Maven/PostgreSQL preflight | URL-01–URL-06, ENG-04/05/06; real events, Maven reports and test exits. |
| 112–120 min | Generate an evidence/gap report and stop. Release remains blocked unless required tests actually pass. | Greenfield attempt | ENG-07/08, ORC-09; explicit `IMPLEMENTED/PARTIAL/UNMET` labels. |

This schedule is still aggressive. ORC-07, ORC-10, and ORC-11 are expected same-day hardening unless the thin slice finishes early. If live-agent, sandbox, or worktree behavior consumes the contingency, preserve the tested coordinator and mark the greenfield run partial rather than replacing it with fabricated/mock evidence.

### 19.2 Remainder of day

1. Complete generalized worktree rollback/safe stop, event-derived metrics, and selective replanning with deterministic tests (ORC-07/10/11).
2. Resolve greenfield defects and obtain actual release approval.
3. Preserve the approved greenfield commit.
4. Run the brownfield expiration workflow with real inspection, schema approval, regression tests, and a clearly labeled injected recovery case.
5. Run the ambiguous-security workflow with a genuine human clarification and plan revision.
6. Re-run full validation, calculate metrics from all actual records, and finish setup/demo documentation.
7. Report every capability as implemented, partial, simulated, or not implemented.

### 19.3 Delivery dependencies

```text
Design approval
  -> clean baseline + adapter preflight
  -> coordinator core
       -> gates/validation/retry/metrics
       -> workspace/recovery/replanning
  -> greenfield live run
  -> greenfield release approval
       -> brownfield expiration run
       -> ambiguous-security clarification/replan run
  -> final validation and engineering summary
```

Brownfield and ambiguous runs depend on an approved greenfield baseline but are otherwise independent and may be prepared in parallel. Final reporting waits for both.

## 20. Human decision record

On 2026-12-04 the human reviewer approved both designs and selected Maven and PostgreSQL for the URL service. The Node/Codex coordinator, role boundaries, state store and governance decisions remain approved. The two-hour milestone targets a greenfield slice.

Individual demonstration runs still record actual human decisions at their design, scope and release gates. Each gate binds to the content reviewed for that run.
