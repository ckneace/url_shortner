"""Shared artifact, Git checkout, and Maven operations for the demos."""

import json
import os
import re
from xml.etree import ElementTree

from .process import host_env, run_process
from .workflow import RUN_ID, TaskError, digest, json_text


JAVA = "src/main/java/com/example/urlshortener/"
TEST = "src/test/java/com/example/urlshortener/"
V1 = "src/main/resources/db/migration/V1__create_url_mappings.sql"
V2 = "src/main/resources/db/migration/V2__add_url_expiration.sql"
V1_COMMIT = "8fa28e3b68a9585a1a5b1dafe154dba88eb17c64"
SECURITY_PROFILE = "src/main/resources/application-security-demo.properties"
RATE_LIMIT_TEST = "securityDemoLimitsCreationOnlyAndLeavesBaselineUnlimited"
UNIT_SUITES = ["FixedWindowRateLimiterTest", "ShortCodeGeneratorTest", "UrlServiceTest", "UrlValidatorTest"]
BASE_SERVICE_FILES = [
    ".gitignore", "pom.xml", "src/main/resources/application.properties", V1,
    *[JAVA + name + ".java" for name in (
        "Application", "controller/ApiExceptionHandler", "controller/ApiProblem", "controller/CreationRateLimitFilter",
        "controller/RequestLoggingFilter", "controller/UrlController", "controller/UrlRequestBodyReader",
        "model/ApiErrorResponse", "model/CreatedUrl", "model/UrlAnalytics", "repository/JdbcUrlRepository",
        "repository/UrlRepository", "service/FixedWindowRateLimiter", "service/ShortCodeGenerator",
        "service/UrlService", "service/UrlServiceException", "service/UrlValidator",
    )],
    *[TEST + "service/" + name + ".java" for name in UNIT_SUITES],
    TEST + "UrlApiIT.java",
]


class Artifacts:
    """Write evidence once and verify its recorded hash whenever it is reused."""

    def __init__(self, state_dir):
        self.state_dir = state_dir

    def directory(self, context):
        if not RUN_ID.fullmatch(context.run_id):
            raise ValueError("Expected a run ID")
        return self.state_dir / context.run_id

    def checkout(self, context):
        return self.directory(context) / "checkout"

    def write(self, context, name, value):
        data = (json_text(value, indent=2) + "\n").encode("utf-8")
        directory = self.directory(context)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.resolve(strict=True) != directory:
            raise ValueError("Invalid run directory")
        with open(directory / name, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
            output.write(data)
        return [{"path": f"{context.run_id}/{name}", "sha256": digest(data)}]

    def read(self, context, task_id, name):
        references = context.states.get(task_id, {}).get("evidence", [])
        if not references or references[0]["path"] != f"{context.run_id}/{name}":
            raise ValueError("Missing upstream evidence")
        path = self.directory(context) / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("Invalid artifact location")
        data = path.read_bytes()
        if digest(data) != references[0]["sha256"]:
            raise ValueError("Upstream evidence hash does not match")
        return json.loads(data)


def create_checkout(cwd):
    cwd.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if cwd.parent.resolve(strict=True) != cwd.parent:
        raise ValueError("Invalid run directory")
    cwd.mkdir(mode=0o700)


def snapshot_files(root, cwd, files, branch, message):
    create_checkout(cwd)
    for path in files:
        copy_project_file(root, cwd, path)
    git(cwd, "init", "-q", "-b", branch)
    git(cwd, "add", "--", *files)
    git(cwd, "commit", "-qm", message)
    return {"commit": git(cwd, "rev-parse", "HEAD"), "tree": git(cwd, "rev-parse", "HEAD^{tree}")}


def copy_project_file(root, cwd, path):
    write_project_file(cwd, path, read_project_file(root, path))


def read_project_file(root, path):
    source = root / path
    if source.resolve(strict=True) != source or not source.is_file():
        raise ValueError("Expected regular source files")
    return source.read_bytes()


def write_project_file(cwd, path, data):
    destination = cwd / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.parent.resolve(strict=True) != destination.parent or destination.is_symlink():
        raise ValueError("Invalid destination path")
    destination.write_bytes(data)


def git(cwd, *args):
    result = run_process("git", [
        "-c", "init.templateDir=", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
        "-c", "user.name=Local Demo Coordinator", "-c", "user.email=coordinator@example.invalid", *args,
    ], cwd=cwd, env=host_env(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1"))
    if result.exit != 0:
        raise TaskError("Git command failed", code="GIT_EXIT", detail={"operation": args[0], "exit": result.exit})
    return result.stdout.strip()


def checkout_status(cwd):
    return git(cwd, "status", "--porcelain", "--untracked-files=all")


def revert_candidate(cwd, candidate, baseline_tree):
    git(cwd, "revert", "--no-edit", candidate)
    return git(cwd, "rev-parse", "HEAD^{tree}") == baseline_tree and not checkout_status(cwd)


def maven_test_env():
    url, username = os.environ.get("TEST_DATABASE_URL", ""), os.environ.get("TEST_DATABASE_USERNAME", "")
    if not re.fullmatch(r"jdbc:postgresql://(?:127\.0\.0\.1|localhost):[0-9]+/[a-zA-Z0-9_]+", url) or not username:
        raise TaskError("Missing local test database", detail={"reason": "TEST_DATABASE_REQUIRED"})
    return host_env(TEST_DATABASE_URL=url, TEST_DATABASE_USERNAME=username,
                    TEST_DATABASE_PASSWORD=os.environ.get("TEST_DATABASE_PASSWORD", ""))


def verify_maven(cwd, *, test_cases, accepted):
    args = ["-B", "-ntp", "-o", "verify"]
    if os.environ.get("MAVEN_REPO_LOCAL"):
        args.insert(0, "-Dmaven.repo.local=" + os.environ["MAVEN_REPO_LOCAL"])
    result = run_process("mvn", args, cwd=cwd, timeout=90, env=maven_test_env())
    command = "mvn -B -ntp -o verify"
    if result.exit != 0:
        raise TaskError("Maven verification failed", detail={"command": command, "exit": result.exit})
    units = [read_test_report(cwd, "surefire", "service." + name) for name in UNIT_SUITES]
    api = read_test_report(cwd, "failsafe", "UrlApiIT")
    missing = [case for case in test_cases if case not in api["methods"]]
    if missing:
        raise TaskError("Missing scenario integration test evidence",
                        detail={"command": command, "exit": result.exit, "missing": missing})
    return {"command": command, "exit": result.exit, "unitTests": sum(suite["total"] for suite in units),
            "integrationTests": api["total"], "testCases": test_cases,
            "reports": [report["sha256"] for report in [*units, api]], "accepted": accepted,
            "target": "disposable local PostgreSQL"}


def read_test_report(cwd, phase, suite):
    data = (cwd / "target" / f"{phase}-reports" / f"TEST-com.example.urlshortener.{suite}.xml").read_bytes()
    if b"<!DOCTYPE" in data:
        raise ValueError("Maven reports must use plain test-suite XML")
    report = ElementTree.fromstring(data)
    total = int(report.get("tests", "0"))
    if report.tag != "testsuite" or total < 1 or any(report.get(key) != "0" for key in ("failures", "errors", "skipped")):
        raise ValueError("Missing passing Maven test report")
    methods = {case.get("name", "").split("(", 1)[0] for case in report.findall("testcase")}
    return {"total": total, "methods": methods, "sha256": digest(data)}
