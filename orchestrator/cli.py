"""Start demos, dispatch checks, and record human decisions."""

from contextlib import closing
import json
from pathlib import Path
import re
import stat
import sys

from .brownfield import brownfield_checks, brownfield_plan
from .codex import codex_task
from .greenfield import greenfield_checks, greenfield_plan
from .report import report_runs
from .scenario_support import V1, Artifacts
from .security import security_checks, security_plan
from .workflow import DEMOS, RUN_ID, Workflow, digest, json_text


USAGE = (
    "Usage: python3 -m orchestrator.cli greenfield-start | greenfield-retry <id> | brownfield-start [prior-run-id] | "
    "brownfield-retry <id> | security-start | security-replan <id> <clarification-subject> <human-source>\n"
    "   or: plan <file> | run <id> | status <id> | report <demo-run-id> [demo-run-id ...] | "
    "approve|reject <id> <gate> <subject> [human-source]"
)


def _file_evidence(root, paths):
    evidence = []
    for path in paths:
        source = root / path
        if source.resolve(strict=True) != source or not source.is_file():
            raise ValueError("Expected a regular workspace file")
        evidence.append({"path": path, "sha256": digest(source.read_bytes())})
    return evidence


def build_checks(root, state_dir, agent=codex_task):
    artifacts = Artifacts(state_dir)

    def release_notes(context):
        review_id, = context.task["dependsOn"]
        review_task = next(task for task in context.plan["tasks"] if task["id"] == review_id)
        test_id, = review_task["dependsOn"]
        tests = artifacts.read(context, test_id, "verification.json")
        review = artifacts.read(context, review_id, "review.json")
        if tests["exit"] != 0 or review["disposition"] != "pass":
            raise ValueError("Release requires passing verification and review")
        return artifacts.write(context, "release-notes.json", {
            "scenario": context.plan["scenario"], "revision": context.revision,
            "validation": {key: tests[key] for key in ("unitTests", "integrationTests", "exit")},
            "review": review["disposition"], "verificationEvidence": context.states[test_id]["evidence"][0],
            "reviewEvidence": context.states[review_id]["evidence"][0],
            "documentation": _file_evidence(root, ["README.md", "SYSTEM_DESIGN.md", "ORCHESTRATION.md", "ENGINEERING_SUMMARY.md"]),
        })

    return {
        "design-files": lambda _: _file_evidence(root, ["AGENTS.md", "SYSTEM_DESIGN.md", "ORCHESTRATION.md"]),
        "service-files": lambda _: _file_evidence(root, ["pom.xml", V1]),
        "setup-file": lambda _: _file_evidence(root, ["README.md"]), "release-notes": release_notes,
        **security_checks(root, state_dir, agent), **brownfield_checks(root, state_dir, agent),
        **greenfield_checks(root, state_dir, agent),
    }


def _create_workspace_plan(workflow, path):
    candidate = json.loads(Path(path).read_bytes())
    if isinstance(candidate, dict) and (
        candidate.get("scenario") in DEMOS or any(
            isinstance(task.get("check"), str) and re.match(r"^(security|brownfield|greenfield)-", task["check"])
            for task in (candidate.get("tasks") or []) if isinstance(task, dict)
        )
    ):
        raise ValueError("Use the built-in start command for the gated scenario")
    return workflow.create(candidate)


def _retry_greenfield(workflow, state_dir, run_id):
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("Expected a greenfield run ID")
    diagnostic = state_dir / run_id / "compile-diagnostic.json"
    if diagnostic.resolve(strict=True) != diagnostic or not diagnostic.is_file():
        raise ValueError("Expected the scoped compiler diagnostic")
    return workflow.retry_greenfield(run_id)


def _report_demo_runs(workflow, run_ids):
    runs = []
    for run_id in dict.fromkeys(run_ids):
        scenario = workflow.read(run_id)["plan"]["scenario"]
        if scenario not in DEMOS:
            raise ValueError("Report requires built-in demo run IDs")
        runs.append({**workflow.status(run_id), "scenario": scenario})
    return report_runs(runs)


def _commands(workflow, state_dir):
    return {
        "greenfield-start": (0, lambda *_: workflow.create(greenfield_plan(with_notes=True))),
        "brownfield-start": (0, lambda prior=None, *_: workflow.create(brownfield_plan(prior, with_notes=True))),
        "security-start": (0, lambda *_: workflow.create(security_plan())),
        "greenfield-retry": (1, lambda run_id, *_: _retry_greenfield(workflow, state_dir, run_id)),
        "brownfield-retry": (1, lambda run_id, *_: workflow.retry_restored_brownfield(run_id)),
        "security-replan": (3, lambda run_id, subject, source, *_: workflow.replan(
            run_id, security_plan(True, with_notes=True), gate_id="scope.clarify", subject=subject, source=source)),
        "plan": (1, lambda path, *_: _create_workspace_plan(workflow, path)),
        "run": (1, lambda run_id, *_: {"state": workflow.run(run_id)}),
        "status": (1, lambda run_id, *_: workflow.status(run_id)),
        "report": (1, lambda *run_ids: _report_demo_runs(workflow, run_ids)),
        "approve": (3, lambda run_id, gate, subject, source=None, *_: {"state": workflow.decide(run_id, gate, subject, True, source)}),
        "reject": (3, lambda run_id, gate, subject, source=None, *_: {"state": workflow.decide(run_id, gate, subject, False, source)}),
    }


def _state_file(state_dir):
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state_dir.resolve(strict=True) != state_dir:
        raise ValueError("Expected a local state directory")
    path = state_dir / "state.db"
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(mode):
        raise ValueError("Expected a regular state file")
    return path


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(USAGE)
        return 0
    root = Path(__file__).resolve().parent.parent
    state_dir = root / ".orchestrator"
    command, *params = args or [""]
    try:
        # Validate arguments before opening the database or creating a state directory.
        required, _ = _commands(None, state_dir).get(command, (None, None))
        if required is None or len(params) < required or not all(params[:required]):
            raise ValueError(USAGE)
        with closing(Workflow(_state_file(state_dir), build_checks(root, state_dir))) as workflow:
            _, execute = _commands(workflow, state_dir)[command]
            result = execute(*params)
            print(json_text(result, indent=2))
            return int(result.get("state") == "stopped")
    except KeyboardInterrupt:
        print("Interrupted. Inspect run status for any stopped checks.", file=sys.stderr)
        return 130
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
