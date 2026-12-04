# Final engineering summary

## Repository and rationale

`url_shortner`, reviewed on `main` at `d5b854866b19f1cca807c727f32a699598c71969` and updated in this submission pass. Spring MVC controllers delegate to framework-free services. JDBC repositories use PostgreSQL for URL mappings and click counts. Flyway preserves the original V1 schema migration and applies V2 for expiration. The Node coordinator stores orchestration state in SQLite and invokes three task-specific Codex roles. [System design](SYSTEM_DESIGN.md) · [Orchestration design](ORCHESTRATION.md)

| Decision | Rationale and trade-off |
| --- | --- |
| Small coordinator with an explicit dependency graph | Existing Codex CLI execution and Node’s SQLite support keep the system local and inspectable. A workflow platform would add deployment infrastructure and could improve crash recovery and distributed coordination at larger scale. |
| Parallel read-only checks and isolated writes | Independent design and test-planning tasks overlap. Coordinator-owned writes, fixed test commands, and approval subjects reduce the scope of a bad change. A separate validator checks evidence before a human can approve release. |
| Atomic click increment before redirect | PostgreSQL commits the count and returns the destination in one update. A storage failure returns `503`, trading redirect availability for consistent counts. The metric counts server-accepted redirects. |
| Additive schema migration and opt-in throttling | A nullable column preserves existing rows. Activation of the existing limiter is a bounded profile change with a shared, in-process quota. The default demo stays local and unauthenticated. |

## Three executed scenarios

The Dec 4 records below summarize real Codex tasks, local Maven verification against PostgreSQL, and recorded human approvals. This summary can be reviewed from a fresh checkout. The underlying local state, checkout copies, and raw artifacts stay in the original `.orchestrator/` directory.

| Scenario | Decomposition and observed controls | Validation and approval |
| --- | --- | --- |
| **Greenfield** · `greenfield-demo` · `2921085b-4b52-4cc5-8951-950807bca2ae` | Pinned scaffold → parallel design and test plan → design approval → source generation and review → Maven → independent evidence review. A compile failure received one bounded repair and a fresh source review. The design and test-plan events started together and overlapped for about 9.6 seconds before the join. | **18 unit + 5 integration**. Creation, redirect, restart persistence, 100 concurrent redirects, validation, and controlled storage failure. Local release subject `1bd8e07f`. Verification SHA-256 prefix `7cd773d2`. |
| **Brownfield** · `main` · `caa28e27-2afb-446a-9850-94f62647ba33` | V1 snapshot → live migration impact review → schema approval → candidate migration and code → Maven → independent evidence review. A report-parsing failure restored the isolated Git tree, then a bounded retry passed. | **19 unit + 9 integration**. V1 links and counts survive V2, expired links return `410`, and a deliberately broken migration rolls back in PostgreSQL. Local release subject `2f00aa7d`. Verification SHA-256 prefix `5015e315`. |
| **Ambiguous security** · `security-demo` · `a9e86d03-dfe0-4bbf-bcfe-91a1b6eae3ed` | Ambiguous request → human chose creation-only throttling → revised plan carried the baseline and invalidated the discovery path → design approval → typed profile configuration → Maven → independent evidence review. The Java limiter already existed. | **19 unit + 6 integration**. The opt-in profile returns `429` and `Retry-After` after ten attempts in a one-minute window. Default creation, redirects, and analytics continue normally. Local release subject `8524afec`. Verification SHA-256 prefix `72184031`. |

See the [portable evidence export](evidence/demo-runs.json) for attempt timestamps, full approval subjects, and verification hashes. The [interview walkthrough](INTERVIEW_WALKTHROUGH.md#three-approval-records) gives the decision timeline and the [README](README.md) gives setup, replay, and test commands. A fresh run with the current coordinator produces a `release-notes.json` artifact before its release gate. The artifact includes verified test and reviewer references plus hashes of the project documentation. The recorded runs above predate that additional check.

In a fresh-checkout smoke test of the current code, the live greenfield Planner produced five ordered steps covering all four packages, and the run stopped at design approval. Brownfield restored the pinned V1 baseline, reviewed the affected source and schema, and waited at schema approval.

## Measured workflow reliability

Sample includes the three completed live scenario runs above. The report uses the coordinator’s recorded events. The deterministic test suite and preliminary runs are outside this sample.

| Metric | Observed | Definition |
| --- | --- | --- |
| Release success | **3/3 (100%)** | Release-approved runs / terminal runs in this sample. |
| Run retry frequency | **2/3 (66.7%)** | Runs with at least one second attempt / selected runs. |
| Verified checkout rollback frequency | **1/3 (33.3%)** | Runs recording a verified Git tree restore / selected runs. The injected database rollback is a separate test. |
| Mean time to recover | **123.5 s (2 incidents)** | From the first failed attempt to the next successful attempt of the same task. Only resolved incidents enter the mean. |
| Mean end-to-end release latency | **1,770.6 s (3 releases)** | Wall time from plan creation to human release approval, including approval waits. Individual releases took **611.5 s**, **1,038.1 s**, and **3,662.0 s**, in table order. |

The sample illustrates controlled recovery and human wait time. It is too small for reliability or performance targets. To reproduce the figures in the original checkout:

```sh
node orchestrator/cli.mjs report \
  2921085b-4b52-4cc5-8951-950807bca2ae \
  caa28e27-2afb-446a-9850-94f62647ba33 \
  a9e86d03-dfe0-4bbf-bcfe-91a1b6eae3ed
```

## Validation, ownership, and limits

- **Implemented and exercised.** Stable API contracts, versioned schema migrations, real PostgreSQL verification, dependency scheduling and synchronization, persisted decisions, exact-subject gates, isolated changes, real Codex review, bounded retries, and scope-driven replanning. The `main` service dry run passed **28/28 tests** against disposable PostgreSQL. [Setup and validation](README.md#verify)
- **Bounded implementations.** The coordinator owns the built-in graphs and agents supply scenario-specific design and verification. The original greenfield response included off-scenario security questions. The greenfield contract scoped generation and verification, and the current prompt explicitly selects the greenfield scenario and asks for ordered steps. Brownfield applies the prepared expiration candidate after a live migration review. Security activates an existing limiter using approved settings. Replanning recognizes the supported clarification and carries an unchanged baseline. An interrupted coordinator lease needs operator recovery or a fresh run. [Workflow controls](ORCHESTRATION.md#10-retry-fallback-and-timeout-policy)
- **Simulated checks.** All **14 coordinator tests** passed. Fixtures force failures and check ordering, approval enforcement, retries, and reporting. The broken Flyway migration is a deliberately injected test against real PostgreSQL. The three table entries come from live runs.
- **Release ownership.** The human chooses scope, reviews high-impact changes, and approves release. The coordinator executes fixed checks, records evidence and verifies artifacts where consumed. The local database is mutable by its filesystem owner and the source label is an operator record. A deployed version would require authenticated approval identities and a protected audit trail.
- **Production assumptions and next steps.** The service binds locally, test data is disposable, and the greenfield code runner uses a verified macOS sandbox. Public rollout would require authentication and abuse controls, TLS, data backup and recovery, load testing, and operational monitoring. A multi-instance service would need a distributed limiter and a measured approach to hot-link counter contention.
