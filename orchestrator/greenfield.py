"""Build the basic service in an isolated checkout after design approval."""

import json
import re

from .codex import STRING, VERDICT, codex_task
from .greenfield_validation import run_greenfield_maven
from .process import run_process
from .scenario_support import JAVA, TEST, V1, V1_COMMIT, Artifacts, checkout_status, create_checkout, git
from .workflow import TaskError, check, gate, has_release_notes, json_text, release_tasks


FIXTURES = [".gitignore", "pom.xml", "src/main/resources/application.properties", V1, TEST + "UrlApiIT.java",
            *[TEST + "service/" + name + ".java" for name in ("UrlServiceTest", "UrlValidatorTest", "ShortCodeGeneratorTest")]]
FILES = {
    "application": "Application", "controller": "controller/UrlController", "errors": "controller/ApiExceptionHandler",
    "problem": "controller/ApiProblem", "errorResponse": "model/ApiErrorResponse", "created": "model/CreatedUrl",
    "analytics": "model/UrlAnalytics", "repository": "repository/UrlRepository", "jdbc": "repository/JdbcUrlRepository",
    "service": "service/UrlService", "validator": "service/UrlValidator", "generator": "service/ShortCodeGenerator",
    "failure": "service/UrlServiceException",
}
CONTRACT = {
    "routes": [
        "POST /api/urls with exactly the url field returns 201 and keys shortCode, shortUrl, originalUrl.",
        "GET /{code} returns 302 with Location and Cache-Control no-store after the atomic count update. HEAD returns 405.",
        "GET /api/urls/{code}/analytics returns 200 and keys shortCode, clickCount. Unknown or malformed codes return 404.",
    ],
    "storage": ("Use Spring JdbcClient, prepared statements, V1 url_mappings and PostgreSQL. INSERT ON CONFLICT "
                "(short_code) DO NOTHING. Increment and retrieve original_url in a single UPDATE RETURNING."),
    "validation": ("Do not fetch, resolve or connect to a destination. Use literal unencoded paths, only HTTP(S) destinations without "
                   "credentials, max 2048 ASCII bytes after URI normalization, 16 KiB request body limit. Reject duplicate JSON keys "
                   "and trailing tokens. Generate cryptographically random ten-character Base62 codes and retry a collision five times total."),
    "errors": ("Every JSON error has error.code, error.message and error.requestId matching the X-Request-Id response header. Use "
               "INVALID_JSON for bad JSON, INVALID_REQUEST for wrong object shape, INVALID_URL for a missing, non-string or invalid url, "
               "UNSUPPORTED_MEDIA_TYPE for 415, PAYLOAD_TOO_LARGE for 413, STORAGE_UNAVAILABLE for a 503 on persistence failure, "
               "CODE_SPACE_RETRY_EXHAUSTED for exhausted collisions, SHORT_URL_NOT_FOUND for 404, and INTERNAL_ERROR for 500. "
               "Put request IDs on responses without logging sensitive data."),
    "layout": ("Use controller, service, repository (port and implementation together), model, and root Spring Boot Application. "
               "The Spring service class wires the configured shortener.public-base-url via Application or its bean constructor. "
               "No authentication, expiration or throttling."),
}
FORBIDDEN_SOURCE = re.compile(
    r"\b(?:ProcessBuilder|Runtime\.getRuntime|java\.io\.(?:File|FileOutputStream)|java\.nio\.file|"
    r"ClassLoader|java\.lang\.reflect|System\.getenv)\b|"
    r"\bjava\.net\.(?!(?:URI|URISyntaxException|IDN|URLDecoder|URLEncoder)\b)|"
    r"\b(?:javax\.net|java\.nio\.channels|java\.rmi|org\.springframework\.web\.client)\.|"
    r"\.\s*(?:toURL|openConnection|openStream)\s*\("
)


def greenfield_plan(*, with_notes=False):
    return {"schemaVersion": 1, "scenario": "basic-url-shortener", "contract": CONTRACT, "tasks": [
        check("scaffold", "greenfield-scaffold"),
        check("design", "greenfield-design", "scaffold"),
        check("test-plan", "greenfield-test-plan", "scaffold"),
        gate("design.approval", "design", "test-plan"),
        check("generate", "greenfield-generate", "design.approval"),
        check("source-review", "greenfield-source-review", "generate"),
        check("maven", "greenfield-maven", "source-review"),
        check("review", "greenfield-review", "maven"),
        *release_tasks("review", with_notes),
    ]}


def greenfield_checks(root, state_dir, agent=codex_task):
    artifacts = Artifacts(state_dir)

    def live(context, role, filename, input_data, schema, *, max_string_length=2000):
        value, detail = agent(root, role, input_data, schema, max_string_length=max_string_length)
        evidence = artifacts.write(context, filename, value)
        if value.get("disposition") == "concern":
            raise TaskError("Codex review raised a concern", code="REVIEW_CONCERN", detail={**detail, "evidence": evidence})
        return {"evidence": evidence, "detail": detail}

    def scaffold(context):
        cwd = artifacts.checkout(context)
        create_checkout(cwd)
        for path in FIXTURES:
            result = run_process("git", ["show", f"{V1_COMMIT}:{path}"], cwd=root)
            if result.exit != 0 or not result.stdout:
                raise ValueError("Missing pinned scaffold file")
            destination = cwd / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("x", encoding="utf-8") as fixture:
                fixture.write(result.stdout)
        git(cwd, "init", "-q", "-b", "greenfield-demo")
        git(cwd, "add", "--", *FIXTURES)
        git(cwd, "commit", "-qm", "Maven, V1 schema and acceptance tests only")
        snapshot = {"commit": git(cwd, "rev-parse", "HEAD"), "sourceFiles": 0}
        return {"evidence": artifacts.write(context, "baseline.json", snapshot), "detail": snapshot}

    def design(context):
        return live(context, "planner", "design.json", {
            "scenario": "clean URL shortener", "contract": CONTRACT, "files": FILES, "schema": "approved V1 supplied in scaffold",
            "objective": "Design the three supplied endpoints. In design, name each package (controller, service, repository, model) and describe its responsibilities and dependencies.",
            "format": "Return exactly five short steps in dependency order, including independent checks within those five entries. Keep each other field under 1,500 characters.",
        }, {"design": STRING, "steps": {"type": "array", "items": STRING}, "risks": STRING, "invariants": STRING},
            max_string_length=5000)

    def test_plan(context):
        return live(context, "validator", "test-plan.json", {
            "scenario": "plan the greenfield acceptance checks before any product code exists", "contract": CONTRACT,
            "format": "Use no more than four short sentences in each field.",
            "checks": ["create", "redirect", "analytics", "restart", "concurrent counts", "bad input", "database failure"],
        }, {"testPlan": STRING, "failureCases": STRING}, max_string_length=5000)

    def repair(context):
        original = artifacts.read(context, "generate", "generated-sources.json")
        notes = artifacts.read(context, "maven", "compile-diagnostic.json")
        errors = notes.get("errors", [])
        files = [key for key, path in FILES.items() if any(JAVA + path + ".java" in line for line in errors)
                 or (path.startswith("service/") and _has_framework_imports(original[key]))]
        if any(FILES[key].startswith("service/") for key in files) and "application" not in files:
            files.append("application")
        if not 1 <= len(files) <= 5:
            raise ValueError("Expected a bounded Java compile repair")
        value, detail = agent(root, "developer", {
            "scenario": "greenfield repair", "contract": CONTRACT,
            "errors": [line.replace(str(root), "<workspace>") for line in errors],
            "instructions": ("Fix only the supplied compile failures and affected class boundaries. Keep services framework-free and "
                             "wire their dependencies in Application. Preserve public method signatures and request ID fields. "
                             "PostgreSQL already bounds lock waits, and JdbcClient autocommit commits the update before redirect."),
            "sources": {key: original[key] for key in files},
        }, {key: STRING for key in files}, max_string_length=6000)
        artifacts.write(context, "repair-lineage.json", {"originalSha256": context.states["generate"]["evidence"][0]["sha256"],
                                                          "repairedFiles": files})
        evidence = artifacts.write(context, _generated_file(context), {**original, **value})
        return {"evidence": evidence, "detail": detail}

    def generate(context):
        _require_approval(context)
        if context.attempt > 1:
            return repair(context)
        plan = artifacts.read(context, "design", "design.json")
        tests = artifacts.read(context, "test-plan", "test-plan.json")
        cwd = artifacts.checkout(context)
        sources = {path: (cwd / path).read_bytes().decode("utf-8") for path in FIXTURES
                   if path.startswith(TEST) or path == V1}
        return live(context, "developer", "generated-sources.json", {
            "scenario": "greenfield", "contract": CONTRACT, "design": plan, "testPlan": tests,
            "targetPackage": "com.example.urlshortener", "outputFiles": FILES,
            "instructions": "Implement only the approved greenfield contract. Use plan notes as context, retaining only their relevant greenfield details.",
            "apiTests": "The real HTTP tests exercise the stated API, restart, concurrent click increments and database failure.",
            "fixtureContracts": sources,
        }, {key: STRING for key in FILES}, max_string_length=12000)

    def source_review(context):
        code = artifacts.read(context, "generate", _generated_file(context))
        for key, path in FILES.items():
            _verify_source(code.get(key), path)
        return live(context, "validator", _review_file(context), {"contract": CONTRACT, "code": code,
                    "scope": "Review only. Flag external HTTP/DNS, shell execution, filesystem operations, data leaks or arbitrary SQL. The coordinator runs trusted tests."},
                    {"disposition": VERDICT, "findings": STRING, "limitation": STRING})

    def verify(context):
        _require_approval(context)
        artifacts.read(context, "source-review", _review_file(context))
        snapshot = artifacts.read(context, "scaffold", "baseline.json")
        code = artifacts.read(context, "generate", _generated_file(context))
        cwd = artifacts.checkout(context)
        if cwd.resolve(strict=True) != cwd or git(cwd, "rev-parse", "HEAD") != snapshot["commit"]:
            raise ValueError("Expected the original scaffold commit")
        original = None if context.attempt == 1 else json.loads((artifacts.directory(context) / "generated-sources.json").read_bytes())
        expected = [] if original is None else sorted("?? " + JAVA + path + ".java" for path in FILES.values())
        if sorted(checkout_status(cwd).splitlines()) != expected:
            raise ValueError("Unexpected files in the run checkout")
        if original is not None:
            for key, path in FILES.items():
                destination = cwd / (JAVA + path + ".java")
                if destination.resolve(strict=True) != destination or destination.read_bytes() != (original[key].strip() + "\n").encode("utf-8"):
                    raise ValueError("Only the prior generated candidate may be repaired")
        for key, path in FILES.items():
            _verify_source(code.get(key), path)
            destination = cwd / (JAVA + path + ".java")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.parent.resolve(strict=True) != destination.parent:
                raise ValueError("Invalid generated source destination")
            with destination.open("x" if original is None else "w", encoding="utf-8") as generated:
                generated.write(code[key].strip() + "\n")
        try:
            report = run_greenfield_maven(cwd, root)
        except TaskError as error:
            errors = error.detail.get("errors", [])
            if context.attempt == 1 and any("COMPILATION ERROR" in line for line in errors):
                error.detail["repairDiagnostic"] = artifacts.write(context, "compile-diagnostic.json", {"errors": errors})[0]
            raise
        git(cwd, "add", "--", *[JAVA + path + ".java" for path in FILES.values()])
        git(cwd, "commit", "-qm", "Build basic shortener with live Codex")
        detail = {**report, "commit": git(cwd, "rev-parse", "HEAD")}
        return {"evidence": artifacts.write(context, "verification.json", detail), "detail": detail}

    def review(context):
        return live(context, "validator", "review.json", {"contract": CONTRACT,
                    "evidence": artifacts.read(context, "maven", "verification.json")},
                    {"disposition": VERDICT, "supportingChecks": STRING, "limitation": STRING})

    return {"greenfield-scaffold": scaffold, "greenfield-design": design, "greenfield-test-plan": test_plan,
            "greenfield-generate": generate, "greenfield-source-review": source_review, "greenfield-maven": verify,
            "greenfield-review": review}


def _require_approval(context):
    expected = greenfield_plan(with_notes=has_release_notes(context.plan))
    if json_text(context.plan) != json_text(expected) or context.states.get("design.approval", {}).get("state") != "approved":
        raise TaskError("Greenfield design requires human approval", code="DESIGN_NOT_APPROVED")


def _generated_file(context):
    return "generated-sources.json" if context.states["generate"]["attempts"] == 1 else "revised-sources.json"


def _review_file(context):
    return "source-review.json" if context.states["source-review"]["attempts"] == 1 else "revised-source-review.json"


def _verify_source(source, path):
    *packages, name = path.split("/")
    package = ".".join(["com.example.urlshortener", *packages])
    if (not isinstance(source, str) or not source.strip().startswith(f"package {package};")
            or not re.search(r"\b(?:class|interface|record)\s+" + name + r"\b", source)
            or FORBIDDEN_SOURCE.search(source) or (path.startswith("service/") and _has_framework_imports(source))):
        raise TaskError("Generated source violates the scoped Java contract", code="SOURCE_SCOPE", detail={"file": path})


def _has_framework_imports(source):
    return bool(re.search(r"import (?:org\.springframework|jakarta)\.", source))
