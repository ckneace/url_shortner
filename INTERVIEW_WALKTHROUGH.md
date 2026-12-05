# URL shortener interview walkthrough

## 4-minute, 20-second walkthrough

Stay on `main`. In the original checkout, [start local PostgreSQL](#rerun-the-service-tests) and load the [`show_run` helper](#show-the-recorded-workflow). In a fresh clone, keep the [portable evidence](evidence/demo-runs.json) open for the original demos. Use the [code tour](README.md#code-tour) to pick files to show and keep the [Planner/Architect role](agents/planner.md) and [coordinator](orchestrator/workflow.py) open for the closing step.

| Time | Show | Say |
| --- | --- | --- |
| **0:00–0:25** | `main` and the approval table below | “The service creates short links, redirects visitors, and counts clicks. I used it to show three engineering workflows with human oversight.” |
| **0:25–1:05** | `show_run "$greenfield"` | “We started from a scaffold with trusted tests. I approved the plan before Codex generated the service. When the first build failed, the coordinator allowed one repair. A separate review and passing tests came before my release approval.” |
| **1:05–2:25** | Start the [brownfield Maven command](#rerun-the-service-tests). Show `show_run "$brownfield"` and Maven’s `BUILD SUCCESS`. | “This service already had data. I approved one nullable expiration column. We tested a broken migration on purpose and verified that PostgreSQL rolled it back. The real migration preserved the old link and its click count. Expired links return `410` without adding clicks.” |
| **2:25–3:15** | `show_run "$security"`. Point to `scope.selected`, `plan.revised`, and the two approvals. | “The request was to make the service more secure. I chose creation-only rate limiting with authentication outside the baseline. The coordinator revised the plan and paused for approval. The eleventh create attempt returned `429` with `Retry-After`, and redirects and analytics still worked.” |
| **3:15–4:20** | Open the Planner/Architect rules, then find `decide` and `replan` in the [coordinator](orchestrator/workflow.py). | “The Planner/Architect defines the design and checks the boundaries between the controller, service, and repository. The Developer proposes the change, and the Validator checks the evidence. The coordinator runs the checks and binds each approval to what I reviewed. I owned the scope and release decisions.” |

## Three approval records

These are the original local decisions from Dec 4, 2026, Central time. The release subject prefix identifies the evidence approved at that gate. The full subject is available in `python3 -m orchestrator.cli status RUN_ID`.

| Demo | Before execution | Release approved | Release subject prefix |
| --- | --- | --- | --- |
| Greenfield | Design approved at 12:47 p.m. | 12:55 p.m. | `1bd8e07f` |
| Brownfield | Schema approved at 12:22 p.m. | 12:36 p.m. | `2f00aa7d` |
| Security | Creation-only scope selected at 11:57 a.m. and revised design approved at 11:59 a.m. | 12:57 p.m. | `8524afec` |

## Show the recorded workflow

From the repository root on `main`, set these variables for the completed runs on this Mac. The helper prints key events and their human decision sources, followed by the recorded Maven result.

```sh
greenfield=2921085b-4b52-4cc5-8951-950807bca2ae
brownfield=caa28e27-2afb-446a-9850-94f62647ba33
security=a9e86d03-dfe0-4bbf-bcfe-91a1b6eae3ed

show_run() {
  python3 -m orchestrator.cli status "$1" | jq -r '
    .events[]
    | select(.event | test("^(gate\\.approved|scope\\.selected|plan\\.revised|attempt\\.failed|recovery\\.)"))
    | [.at, .event, (.task // "-"), ((.detail.subject // .detail.to // "-")[0:8]), (.detail.source // "-")]
    | @tsv'
  jq '{unitTests, integrationTests, exit, accepted}' ".orchestrator/$1/verification.json"
}
```

The greenfield record shows **18 unit and 5 integration tests passed**, including 100 concurrent redirects with an exact click count. The security record shows **19 unit and 6 integration tests passed**, covering the default and opt-in profiles. The run IDs and evidence under `.orchestrator/` belong to this checkout. A fresh clone can rerun the Maven suites and gets new IDs for its workflow runs.

## Brownfield rerun on `main`

The Dec 4 dry run against local PostgreSQL finished in about **8 seconds** with a warm Maven cache. Maven reported **19 unit tests and 9 integration tests passed**, with zero failures, errors, or skips. See `target/failsafe-reports/com.example.urlshortener.UrlApiIT.txt` for the fresh integration summary.

- The V1 link kept its destination and seven clicks through V2. The next redirect raised its count to eight.
- An expired link returned `410`, and its existing analytics stayed available. Invalid expiration was rejected and omitted expiration preserved the original response shape.
- Flyway logged an error during the deliberately broken migration. The test confirmed that PostgreSQL rolled back the schema change before applying the real V2 migration.

## Agents and orchestration to show

| Open | Point out |
| --- | --- |
| [Planner/Architect](agents/planner.md), [Developer](agents/developer.md), [Validator](agents/validator.md) | Show the Planner/Architect’s four-package and REST design rules. The Developer proposes source or settings within the approved design. The Validator independently reviews the evidence before human release approval. |
| [Codex adapter](orchestrator/codex.py) | `codex_task` calls the real Codex CLI with the role’s instructions and validates the structured reply. |
| [Workflow coordinator](orchestrator/workflow.py) | `decide` checks the reviewed subject before it records approval. `replan` preserves unaffected evidence and invalidates affected work. The coordinator persists state, runs permitted work in dependency order, and records what happened. |

If asked for a recovery example, show `attempt.failed` and `recovery.retry_authorized` in the brownfield record. The original run restored the isolated checkout after a validation failure, then retried. The fresh Maven run separately exercises PostgreSQL migration rollback.

## Rerun the service tests

Use Java 21, Maven, and a running local PostgreSQL instance. Follow the [database setup in the README](README.md#verify) for a fresh environment. The prepared test database and warm Maven cache on this Mac use these settings:

```sh
export TEST_DATABASE_URL=jdbc:postgresql://127.0.0.1:55432/url_shortener_test
export TEST_DATABASE_USERNAME=shortener_it
export MAVEN_REPO_LOCAL=/private/tmp/shortener-maven
```

If the prepared server is stopped, start it with the Homebrew PostgreSQL 17 binary:

```sh
pg_bin="$(brew --prefix postgresql@17)/bin"
pg_dir=/private/tmp/url-shortener-pg.7BCT40
"$pg_bin/pg_ctl" -D "$pg_dir/data" -l "$pg_dir/postgres.log" \
  -o "-h 127.0.0.1 -p 55432 -k $pg_dir" -w start
```

For the timed demo, run only the brownfield command below. `main` hosts all three workflows. The extra branches preserve the reviewed greenfield and security snapshots for independent testing. Create their detached worktrees only when testing those snapshots. Keep the cache override for the prepared Mac setup, or omit it to use Maven’s default cache.

```sh
# Brownfield. Run from main. This is the command for the timed demo.
mvn --offline --batch-mode -Dstyle.color=never -Dmaven.repo.local="$MAVEN_REPO_LOCAL" verify

# Greenfield. The shared test fixture also includes a separate security case.
git worktree add --detach ../url-greenfield-demo origin/greenfield-demo
mvn -f ../url-greenfield-demo/pom.xml -Dmaven.repo.local="$MAVEN_REPO_LOCAL" \
  '-Dit.test=UrlApiIT#createsAndRedirectsUsingTheConfiguredOriginAndOriginalDestination+countsAllOneHundredConcurrentRedirects+preservesLinksAndCountsAcrossApplicationRestart+rejectsBadBodiesAndNeverFetchesDestination+returns503AndDoesNotRedirectWhenTheCounterCannotCommit' verify

# Security. The suite exercises both the default and security-demo profiles.
git worktree add --detach ../url-security-demo origin/security-demo
mvn -f ../url-security-demo/pom.xml -Dmaven.repo.local="$MAVEN_REPO_LOCAL" verify
```

For a cold Maven cache, omit `--offline` on the first brownfield run so Maven can download dependencies.

For a live API demo, follow [main’s startup and curl examples](README.md#run-locally) and run the commands in the chosen checkout. Give each snapshot its own disposable application database so Flyway applies the right schema history. Start the security snapshot with `SPRING_PROFILES_ACTIVE=security-demo`.

## Start a fresh Codex workflow run

Run these commands from `main` with Python 3.9 or newer, SQLite 3.37 or newer, a signed-in Codex CLI, a warmed Maven cache, and the local PostgreSQL test setup. The live greenfield runner uses the macOS sandbox.

| Demo | Start command | First human decision |
| --- | --- | --- |
| Greenfield | `python3 -m orchestrator.cli greenfield-start` | `design.approval` |
| Brownfield | `python3 -m orchestrator.cli brownfield-start` | `schema.approval` |
| Security | `python3 -m orchestrator.cli security-start` | Choose the creation-only scope, then approve the revised design. |

Use the printed ID with `python3 -m orchestrator.cli run RUN_ID` and inspect `python3 -m orchestrator.cli status RUN_ID` at each pause. After a human reviews and approves the exact subject, record it with `python3 -m orchestrator.cli approve RUN_ID GATE SUBJECT 'source of human approval'`, then resume with `run`. At the security clarification pause, record the actual scope decision with `python3 -m orchestrator.cli security-replan RUN_ID CLARIFICATION_SUBJECT 'source of human decision'` and resume to the design gate. The final `release.approval` is a separate decision after validation and release notes. Brownfield uses the pinned V1 commit from a full clone. If the original `.orchestrator/` is unavailable, use the [portable evidence](evidence/demo-runs.json) and [recorded results](ENGINEERING_SUMMARY.md#three-executed-scenarios) for the original demos.
