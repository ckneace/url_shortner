"""Review and apply the prepared link-expiration change after schema approval."""

from difflib import unified_diff
import json
import re

from .codex import STRING, VERDICT, codex_task
from .scenario_support import (
    BASE_SERVICE_FILES, JAVA, RATE_LIMIT_TEST, SECURITY_PROFILE, TEST, V1, V1_COMMIT, V2, Artifacts,
    checkout_status, create_checkout, git, maven_test_env, read_project_file, revert_candidate,
    snapshot_files, verify_maven, write_project_file,
)
from .workflow import RUN_ID, TaskError, check, digest, gate, has_release_notes, json_text, release_tasks


MIGRATION = "ALTER TABLE url_mappings ADD COLUMN expires_at TIMESTAMPTZ;\n"
CHANGED = [V2, *[JAVA + name + ".java" for name in (
    "controller/ApiExceptionHandler", "controller/ApiProblem", "controller/UrlController", "controller/UrlRequestBodyReader",
    "model/CreateUrlRequest", "model/CreatedUrl", "repository/JdbcUrlRepository", "repository/UrlRepository",
    "service/UrlService", "service/UrlServiceException",
)], TEST + "UrlApiIT.java", TEST + "service/UrlServiceTest.java"]
ACCEPTANCE = ["migratesLegacyLinkAndPreservesAnalytics", "expiresLinksWithoutIncrementingAnalytics",
              "rejectsInvalidExpirationAndKeepsNoExpirationShape"]
POLICY = {
    "create": "expiresAt may be null or omitted. A supplied value must be a future ISO 8601 timestamp with an offset.",
    "output": "Return normalized UTC expiresAt only when supplied.",
    "redirect": "Return 410 without Location or a count increment when expires_at is at or before statement time.",
    "legacy": "Preserve existing mappings and counts. Existing rows have null expires_at.",
    "analytics": "Expired links retain read-only analytics. Unknown codes still return 404.",
}


def brownfield_plan(baseline_run=None, *, with_notes=False):
    if baseline_run and not RUN_ID.fullmatch(baseline_run):
        raise ValueError("Expected a saved brownfield run ID")
    baseline = {"baselineRun": baseline_run} if baseline_run else {}
    return {"schemaVersion": 1, "scenario": "url-expiration", **baseline,
            "policy": POLICY, "migrationSha256": digest(MIGRATION), "tasks": [
                check("baseline.snapshot", "brownfield-baseline"),
                check("schema.propose", "brownfield-review", "baseline.snapshot"),
                gate("schema.approval", "schema.propose"),
                check("validation.maven", "brownfield-verify", "schema.approval"),
                check("validation.review", "brownfield-validator", "validation.maven"),
                *release_tasks("validation.review", with_notes),
            ]}


def brownfield_checks(root, state_dir, agent=codex_task):
    artifacts = Artifacts(state_dir)

    def baseline(context):
        cwd = artifacts.checkout(context)
        prior = context.plan.get("baselineRun")
        if prior:
            snapshot = _restore_baseline(state_dir, cwd, prior)
        elif (root / V2).exists() or (root / V2).is_symlink():
            snapshot = _checkout_baseline(root, cwd, V1_COMMIT)
        else:
            snapshot = snapshot_files(root, cwd, [*BASE_SERVICE_FILES, SECURITY_PROFILE],
                                      "brownfield-demo", "Snapshot service before link expiration")
        return {"evidence": artifacts.write(context, "baseline.json", snapshot), "detail": snapshot}

    def schema_review(context):
        snapshot = artifacts.read(context, "baseline.snapshot", "baseline.json")
        cwd = artifacts.checkout(context)
        _require_baseline(cwd, snapshot)
        candidate = _read_candidate(root)
        candidate_hashes = _candidate_hashes(candidate)
        candidate_diff = _candidate_diff(cwd, candidate)
        paths = [V1, *[JAVA + name + ".java" for name in (
            "controller/UrlController", "service/UrlService", "repository/JdbcUrlRepository",
        )]]
        sources = {path: git(cwd, "show", f"{snapshot['commit']}:{path}") for path in paths}
        value, detail = agent(root, "planner", {"scenario": "brownfield link expiration", "current": sources,
                                               "proposed": {"policy": POLICY, "migration": MIGRATION, "affectedPaths": CHANGED,
                                                            "candidateDiff": candidate_diff},
                                               "verify": ACCEPTANCE},
                              {"impact": STRING, "migrationRisk": STRING, "acceptance": STRING})
        evidence = artifacts.write(context, "schema-review.json", {
            "policy": POLICY, "migration": MIGRATION, **value,
            "candidateHashes": candidate_hashes, "candidateDiff": candidate_diff,
        })
        return {"evidence": evidence, "detail": detail}

    def verify(context):
        expected = brownfield_plan(context.plan.get("baselineRun"), with_notes=has_release_notes(context.plan))
        if json_text(context.plan) != json_text(expected) or context.states.get("schema.approval", {}).get("state") != "approved":
            raise TaskError("The migration requires explicit approval", code="SCHEMA_NOT_APPROVED")
        snapshot = artifacts.read(context, "baseline.snapshot", "baseline.json")
        schema = artifacts.read(context, "schema.propose", "schema-review.json")
        candidate_files = _read_candidate(root)
        if _candidate_hashes(candidate_files) != schema.get("candidateHashes"):
            raise TaskError("Candidate files differ from the reviewed version. Start a new run for approval.",
                            code="SCHEMA_CANDIDATE_CHANGED")
        maven_test_env()
        cwd = artifacts.checkout(context)
        _require_baseline(cwd, snapshot)
        # Reuse the exact bytes checked against the approved evidence above.
        for path, data in candidate_files.items():
            write_project_file(cwd, path, data)
        git(cwd, "add", "--", *CHANGED)
        git(cwd, "commit", "-qm", "Apply approved expiration migration and use cases")
        candidate = git(cwd, "rev-parse", "HEAD")
        try:
            report = verify_maven(cwd, test_cases=[*ACCEPTANCE, RATE_LIMIT_TEST], accepted=ACCEPTANCE)
            detail = {**report, "candidate": candidate}
            return {"evidence": artifacts.write(context, "verification.json", detail), "detail": detail}
        except Exception as error:
            restored = revert_candidate(cwd, candidate, snapshot["tree"])
            raise TaskError("Expiration verification failed", code="BROWNFIELD_VALIDATION_FAILED",
                            detail={**getattr(error, "detail", {}), "restored": restored}) from error

    def review(context):
        report = artifacts.read(context, "validation.maven", "verification.json")
        value, detail = agent(root, "validator", {"scenario": "brownfield link expiration", "policy": POLICY, "evidence": report},
                              {"disposition": VERDICT, "supportingChecks": STRING, "limitation": STRING})
        evidence = artifacts.write(context, "review.json", value)
        if value["disposition"] != "pass":
            raise TaskError("Validator raised a concern", code="REVIEW_CONCERN", detail=detail)
        return {"evidence": evidence, "detail": detail}

    return {"brownfield-baseline": baseline, "brownfield-review": schema_review, "brownfield-verify": verify,
            "brownfield-validator": review}


def _require_baseline(cwd, snapshot):
    if (cwd.resolve(strict=True) != cwd or git(cwd, "rev-parse", "HEAD^{tree}") != snapshot["tree"]
            or checkout_status(cwd)):
        raise ValueError("Expected a clean pre-expiration baseline")


def _read_candidate(root):
    files = {path: read_project_file(root, path) for path in CHANGED}
    if files[V2] != MIGRATION.encode("utf-8"):
        raise TaskError("Expected the prescribed expiration migration", code="SCHEMA_CANDIDATE_CHANGED")
    return files


def _candidate_hashes(files):
    return {path: digest(data) for path, data in files.items()}


def _candidate_diff(cwd, files):
    diffs = []
    for path, data in files.items():
        exists = (cwd / path).exists()
        before = read_project_file(cwd, path) if exists else b""
        diffs.extend(unified_diff(before.decode("utf-8").splitlines(keepends=True),
                                  data.decode("utf-8").splitlines(keepends=True),
                                  fromfile="a/" + path if exists else "/dev/null", tofile="b/" + path))
    return "".join(diffs)


def _restore_baseline(state_dir, cwd, prior):
    if not RUN_ID.fullmatch(prior):
        raise ValueError("Expected a saved brownfield run ID")
    saved = state_dir / prior
    previous = saved / "checkout"
    if previous.resolve(strict=True) != previous:
        raise ValueError("Invalid baseline checkout")
    snapshot = json.loads((saved / "baseline.json").read_bytes())
    if not isinstance(snapshot.get("tree"), str):
        raise ValueError("Missing saved baseline tree")
    return _checkout_baseline(previous, cwd, snapshot["commit"], snapshot["tree"])


def _checkout_baseline(source, cwd, commit, expected_tree=None):
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Invalid baseline commit")
    tree = git(source, "rev-parse", commit + "^{tree}")
    if (expected_tree and tree != expected_tree) or V2 in git(source, "ls-tree", "-r", "--name-only", commit).splitlines():
        raise ValueError("Expected a verified pre-expiration snapshot")
    create_checkout(cwd)
    git(cwd, "init", "-q", "-b", "brownfield-demo")
    git(cwd, "fetch", "--no-tags", source, commit)
    git(cwd, "checkout", "-B", "brownfield-demo", "FETCH_HEAD")
    return {"commit": commit, "tree": tree}
