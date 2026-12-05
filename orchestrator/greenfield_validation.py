"""Run generated Java only after the macOS sandbox passes boundary probes."""

import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from .process import run_process
from .scenario_support import maven_test_env, read_test_report
from .workflow import TaskError, json_text


INTEGRATION_CASES = [
    "createsAndRedirectsUsingTheConfiguredOriginAndOriginalDestination",
    "countsAllOneHundredConcurrentRedirects",
    "preservesLinksAndCountsAcrossApplicationRestart",
    "rejectsBadBodiesAndNeverFetchesDestination",
    "returns503AndDoesNotRedirectWhenTheCounterCannotCommit",
]
UNIT_SUITES = ["ShortCodeGeneratorTest", "UrlServiceTest", "UrlValidatorTest"]
DENIAL = re.compile(r"Operation not permitted|Permission denied")


def run_greenfield_maven(cwd, project_root):
    if sys.platform != "darwin":
        raise ValueError("Install a verified test sandbox before running generated code")
    base = maven_test_env()
    if not base.get("JAVA_HOME"):
        raise ValueError("Set JAVA_HOME to the Java 21 installation")
    java = Path(base["JAVA_HOME"]).resolve(strict=True)
    cache = Path(os.environ.get("MAVEN_REPO_LOCAL") or Path(base["HOME"]) / ".m2" / "repository").resolve(strict=True)
    location = run_process("/usr/bin/which", ["mvn"], cwd=cwd)
    if location.exit != 0:
        raise ValueError("Maven not found")
    maven = Path(location.stdout.strip()).resolve(strict=True)
    temp = cwd / ".orchestrator" / "sandbox-tmp"
    temp.mkdir(mode=0o700, parents=True, exist_ok=True)
    settings = temp / "settings.xml"
    settings.write_text("<settings/>\n", encoding="utf-8")
    profile = _system_profile(cwd, java, cache, maven.parent.parent)
    environment = dict(base, TMPDIR=str(temp), MAVEN_SKIP_RC="1", JAVA_TOOL_OPTIONS=f"-Djava.io.tmpdir={temp}")

    def sandboxed(command, args, timeout=30):
        return run_process("/usr/bin/sandbox-exec", ["-p", profile, command, *args], cwd=cwd,
                           timeout=timeout, capture_stderr=True, env=environment)

    with TemporaryDirectory(prefix="greenfield-boundary-") as outside:
        blocked_read = sandboxed("/bin/cat", [project_root / "AGENTS.md"])
        allowed_read = sandboxed("/bin/cat", [cwd / "pom.xml"])
        blocked_write = sandboxed("/usr/bin/touch", [Path(outside) / "canary"])
        blocked_network = sandboxed("/usr/bin/nc", ["-G", "1", "-vz", "192.0.2.1", "443"])
    blocked = (blocked_read, blocked_write, blocked_network)
    if allowed_read.exit != 0 or not all(result.exit != 0 and DENIAL.search(result.stderr) for result in blocked):
        raise TaskError("Generated-code sandbox preflight failed", code="SANDBOX_PREFLIGHT", detail={
            "read": blocked_read.exit, "allowed": allowed_read.exit, "write": blocked_write.exit,
            "network": blocked_network.exit, "diagnostic": allowed_read.stderr.strip()[:400],
        })

    args = [
        "-B", "-ntp", "-o", "-s", str(settings), "-Daether.syncContext.named.factory=noop", f"-Dmaven.repo.local={cache}",
        f"-DargLine=-javaagent:{cache / 'org/mockito/mockito-core/5.17.0/mockito-core-5.17.0.jar'}",
        "-Dit.test=UrlApiIT#" + "+".join(INTEGRATION_CASES), "clean", "verify",
    ]
    command = ["mvn", *args]
    result = sandboxed(maven, args, timeout=120)
    if result.exit != 0:
        errors = [line for line in result.stdout.splitlines() if re.search(r"\[ERROR\]|Failures: [1-9]|Errors: [1-9]", line)]
        stderr = [line for line in result.stderr.splitlines() if DENIAL.search(line) or line.startswith("sandbox-exec:")]
        raise TaskError("Greenfield Maven verification failed", code="GREENFIELD_MAVEN_FAILED",
                        detail={"command": command, "exit": result.exit, "errors": errors[:16] + stderr[-3:]})
    units = [read_test_report(cwd, "surefire", "service." + name) for name in UNIT_SUITES]
    api = read_test_report(cwd, "failsafe", "UrlApiIT")
    if api["methods"] != set(INTEGRATION_CASES):
        raise ValueError("Missing greenfield HTTP acceptance evidence")
    return {"command": command, "exit": result.exit, "sandbox": "macOS filesystem sandbox with loopback networking",
            "unitTests": sum(suite["total"] for suite in units), "integrationTests": api["total"],
            "accepted": INTEGRATION_CASES, "reports": [report["sha256"] for report in [*units, api]]}


def _system_profile(cwd, java, cache, maven):
    paths = " ".join(f"(subpath {json_text(str(path))})" for path in (cwd, java, cache, maven))
    return f'''(version 1)
    (allow default)
    (deny file-read-data (subpath "/Users") (subpath "/private/tmp") (subpath "/private/var/folders")
      (subpath "/Volumes") (subpath "/private/etc/ssh"))
    (allow file-read-data {paths})
    (deny file-write*)
    (allow file-write* (subpath {json_text(str(cwd))}) (literal "/dev/null"))
    (deny network*)
    (allow network-bind (local ip "localhost:*"))
    (allow network-inbound (local ip "localhost:*"))
    (allow network-outbound (remote ip "localhost:*"))'''
