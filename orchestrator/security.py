"""Clarify the security request and enable the approved rate-limit profile."""

from .codex import INTEGER, STRING, VERDICT, codex_task
from .scenario_support import (
    BASE_SERVICE_FILES, JAVA, RATE_LIMIT_TEST, SECURITY_PROFILE, V2, Artifacts, checkout_status,
    git, maven_test_env, revert_candidate, snapshot_files, verify_maven,
)
from .workflow import TaskError, check, digest, gate, has_release_notes, json_text, release_tasks


SCOPE = {"endpoint": "POST /api/urls", "attempts": 10, "windowSeconds": 60}
SCOPE_CHOICES = ["creation-limit", "analytics-access", "destination-review"]
ACCEPTED = ["creation-429", "retry-after", "redirect-unchanged", "analytics-unchanged", "baseline-unlimited"]


def security_plan(revised=False, *, with_notes=False):
    baseline = check("baseline.snapshot", "security-baseline")
    if not revised:
        return {"schemaVersion": 1, "scenario": "creation-rate-limit", "request": "Make the URL shortener more secure",
                "tasks": [baseline, check("scope.propose", "security-discovery"),
                          gate("scope.clarify", "baseline.snapshot", "scope.propose")]}
    return {"schemaVersion": 1, "scenario": "creation-rate-limit", "scope": SCOPE, "tasks": [
        baseline,
        check("plan.refine", "security-plan", "baseline.snapshot"),
        gate("design.approval", "plan.refine"),
        check("config.propose", "security-config", "design.approval"),
        check("config.apply", "security-apply", "config.propose"),
        check("validation.maven", "security-maven", "config.apply"),
        check("validation.review", "security-review", "validation.maven"),
        *release_tasks("validation.review", with_notes),
    ]}


def security_checks(root, state_dir, agent=codex_task):
    artifacts = Artifacts(state_dir)

    def baseline(context):
        files = [*BASE_SERVICE_FILES, JAVA + "model/CreateUrlRequest.java", V2]
        snapshot = snapshot_files(root, artifacts.checkout(context), files, "security-demo",
                                  "Snapshot the local service with the creation limit disabled")
        return {"evidence": artifacts.write(context, "baseline.json", snapshot), "detail": snapshot}

    def discovery(context):
        value, detail = agent(root, "planner", {
            "scenario": "ambiguous security request", "request": context.plan["request"],
            "choices": SCOPE_CHOICES, "localOnly": True,
        }, {"clarification": STRING, "choices": _choices(SCOPE_CHOICES), "tradeoffs": STRING})
        _require_scope(set(value["choices"]) == set(SCOPE_CHOICES), detail)
        return {"evidence": artifacts.write(context, "discovery.json", value), "detail": detail}

    def plan(context):
        value, detail = agent(root, "planner", {
            "scenario": "revised security request", "selected": SCOPE, "authentication": "excluded", "checks": ACCEPTED,
            "proposedSteps": ["enable profile configuration", "run Maven verification", "review evidence"],
        }, {"rationale": STRING, "checks": _choices(ACCEPTED), "limitation": STRING})
        _require_scope(set(value["checks"]) == set(ACCEPTED), detail)
        return {"evidence": artifacts.write(context, "revised-plan.json", value), "detail": detail}

    def configuration(context):
        _require_design_approval(context)
        proposal = artifacts.read(context, "plan.refine", "revised-plan.json")
        value, detail = agent(root, "developer", {"approved": SCOPE, "plannedChecks": proposal["checks"],
                                                   "profile": "security-demo"}, {
            "endpoint": {"type": "string", "enum": [SCOPE["endpoint"]]}, "attempts": INTEGER,
            "windowSeconds": INTEGER, "rationale": STRING,
        })
        _require_scope(_approved_config(value), detail)
        return {"evidence": artifacts.write(context, "proposed-configuration.json", value), "detail": detail}

    def apply(context):
        _require_design_approval(context)
        maven_test_env()
        proposal = artifacts.read(context, "config.propose", "proposed-configuration.json")
        snapshot = artifacts.read(context, "baseline.snapshot", "baseline.json")
        cwd = artifacts.checkout(context)
        if (not _approved_config(proposal) or cwd.resolve(strict=True) != cwd
                or git(cwd, "rev-parse", "HEAD") != snapshot["commit"] or checkout_status(cwd)):
            raise ValueError("Expected the clean baseline and approved configuration")
        data = ("shortener.creation-limit.enabled=true\n"
                f"shortener.creation-limit.attempts={proposal['attempts']}\n"
                f"shortener.creation-limit.window-seconds={proposal['windowSeconds']}\n")
        with (cwd / SECURITY_PROFILE).open("x", encoding="utf-8") as profile:
            profile.write(data)
        git(cwd, "add", "--", SECURITY_PROFILE)
        git(cwd, "commit", "-qm", "Enable the approved creation-only rate limit")
        change = {"commit": git(cwd, "rev-parse", "HEAD"), "path": SECURITY_PROFILE, "sha256": digest(data)}
        return {"evidence": artifacts.write(context, "applied.json", change), "detail": change}

    def verify(context):
        _require_design_approval(context)
        cwd = artifacts.checkout(context)
        change = artifacts.read(context, "config.apply", "applied.json")
        snapshot = artifacts.read(context, "baseline.snapshot", "baseline.json")
        if (cwd.resolve(strict=True) != cwd or git(cwd, "rev-parse", "HEAD") != change["commit"]
                or checkout_status(cwd) or digest((cwd / SECURITY_PROFILE).read_bytes()) != change["sha256"]
                or git(cwd, "diff", "--name-only", snapshot["commit"], change["commit"]) != SECURITY_PROFILE):
            raise ValueError("Unreviewed checkout changes")
        try:
            report = verify_maven(cwd, test_cases=[RATE_LIMIT_TEST], accepted=ACCEPTED)
            return {"evidence": artifacts.write(context, "verification.json", report), "detail": report}
        except Exception as error:
            restored = revert_candidate(cwd, change["commit"], snapshot["tree"])
            raise TaskError("Validation failed", code="SECURITY_VALIDATION_FAILED",
                            detail={**getattr(error, "detail", {}), "restored": restored}) from error

    def review(context):
        report = artifacts.read(context, "validation.maven", "verification.json")
        value, detail = agent(root, "validator", {"expected": SCOPE, "checks": ACCEPTED, "evidence": report}, {
            "disposition": VERDICT, "supportingChecks": _choices(ACCEPTED), "limitation": STRING,
        })
        _require_scope(value["disposition"] == "pass" and set(value["supportingChecks"]) == set(ACCEPTED), detail)
        return {"evidence": artifacts.write(context, "review.json", value), "detail": detail}

    return {"security-baseline": baseline, "security-discovery": discovery, "security-plan": plan,
            "security-config": configuration, "security-apply": apply, "security-maven": verify,
            "security-review": review}


def _choices(values):
    return {"type": "array", "items": {"type": "string", "enum": values}}


def _require_scope(allowed, detail):
    if not allowed:
        raise TaskError("Agent output is outside the approved scope", code="CODEX_SCOPE", detail=detail)


def _require_design_approval(context):
    expected = security_plan(True, with_notes=has_release_notes(context.plan))
    if json_text(context.plan) != json_text(expected) or context.states.get("design.approval", {}).get("state") != "approved":
        raise TaskError("The revised design requires human approval", code="DESIGN_NOT_APPROVED")


def _approved_config(value):
    return all(value.get(key) == approved for key, approved in SCOPE.items())
