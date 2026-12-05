"""Verify workflow state, human gates, and compatibility with the original runner."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

from .brownfield import CHANGED, MIGRATION, brownfield_checks, brownfield_plan
from .cli import build_checks
from .codex import STRING, parse_reply
from .greenfield import _verify_source, greenfield_checks, greenfield_plan
from .process import run_process
from .report import report_runs
from .scenario_support import V2, Artifacts
from .security import security_checks, security_plan
from .workflow import TaskContext, TaskError, Workflow, check, digest, gate, json_text, validate_plan


EVIDENCE = [{"path": "example.md", "sha256": digest("example")}]
SIMULATED = "Simulated test decision"


def plan(*tasks, scenario="test"):
    return {"schemaVersion": 1, "scenario": scenario, "tasks": list(tasks)}


class WorkflowTests(unittest.TestCase):
    def test_rejects_invalid_graphs(self):
        for tasks, message in (
            ([check("a", "a", "unknown")], "Unknown dependency"),
            ([check("a", "a", "b"), check("b", "b", "a")], "cycle"),
            ([check("a", "a"), check("a", "a")], "duplicate"),
            ([check("a", "missing")], "Unsupported"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                validate_plan(plan(*tasks), {"a", "b"})

    def test_parallel_checks_join_and_hold_a_lease(self):
        barrier = Barrier(2, timeout=5)
        finished = []
        with TemporaryDirectory() as directory:
            db = Path(directory) / "state.db"

            def parallel(context):
                barrier.wait()
                with closing(Workflow(db, {})) as other:
                    with self.assertRaisesRegex(ValueError, "leased"):
                        other.run(context.run_id)
                finished.append(context.task["id"])
                return EVIDENCE

            def join(_):
                self.assertCountEqual(finished, ["a", "b"])
                return EVIDENCE

            with closing(Workflow(db, {"parallel": parallel, "join": join})) as workflow:
                run = workflow.create(plan(check("a", "parallel"), check("b", "parallel"), check("join", "join", "a", "b")))
                self.assertEqual(workflow.run(run["id"]), "complete")

    def test_approval_survives_reopening_and_requires_exact_subject(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "state.db"
            checks = {"a": lambda _: EVIDENCE}
            with closing(Workflow(db, checks)) as workflow:
                run_id = workflow.create(plan(check("a", "a"), gate("design", "a"), check("after", "a", "design")))["id"]
                self.assertEqual(workflow.run(run_id), "awaiting_approval")
                subject = workflow.status(run_id)["tasks"]["design"]["subject"]
            with closing(Workflow(db, checks)) as workflow:
                self.assertEqual(workflow.run(run_id), "awaiting_approval")
                with self.assertRaisesRegex(ValueError, "not awaiting"):
                    workflow.decide(run_id, "design", "wrong", True)
                self.assertEqual(workflow.status(run_id)["tasks"]["after"]["attempts"], 0)
                self.assertEqual(workflow.decide(run_id, "design", subject, True), "approved")
                self.assertEqual(workflow.run(run_id), "complete")

    def test_rejection_blocks_dispatch(self):
        with closing(Workflow(":memory:", {"a": lambda _: EVIDENCE})) as workflow:
            run_id = workflow.create(plan(gate("design"), check("a", "a", "design")))["id"]
            self.assertEqual(workflow.run(run_id), "awaiting_approval")
            subject = workflow.status(run_id)["tasks"]["design"]["subject"]
            self.assertEqual(workflow.decide(run_id, "design", subject, False), "rejected")
            self.assertEqual(workflow.run(run_id), "stopped")
            self.assertEqual(workflow.status(run_id)["tasks"]["a"]["attempts"], 0)

    def test_transient_failures_retry_once_and_validate_evidence(self):
        def busy(_):
            raise TaskError("Busy", code="EBUSY")

        def recovers(context):
            return busy(context) if context.attempt == 1 else EVIDENCE

        for handler, attempts, outcome in ((recovers, 2, "complete"), (busy, 2, "stopped"),
                                            (lambda _: [], 1, "stopped")):
            with self.subTest(outcome=outcome, attempts=attempts), closing(Workflow(":memory:", {"a": handler})) as workflow:
                run_id = workflow.create(plan(check("a", "a"), check("after", "a", "a")))["id"]
                self.assertEqual(workflow.run(run_id), outcome)
                tasks = workflow.status(run_id)["tasks"]
                self.assertEqual(tasks["a"]["attempts"], attempts)
                if outcome == "complete":
                    self.assertEqual(tasks["a"]["evidence"], EVIDENCE)
                else:
                    self.assertEqual(tasks["after"]["state"], "pending")

    def test_interrupt_in_worker_or_coordinator_stops_unfinished_checks(self):
        def interrupted(_):
            raise KeyboardInterrupt

        for check_interrupted in (True, False):
            handler = interrupted if check_interrupted else lambda _: EVIDENCE
            with self.subTest(check_interrupted=check_interrupted), closing(Workflow(":memory:", {"a": handler})) as workflow:
                run_id = workflow.create(plan(check("a", "a"), gate("after", "a")))["id"]
                with self.assertRaises(KeyboardInterrupt):
                    if check_interrupted:
                        workflow.run(run_id)
                    else:
                        with patch("orchestrator.workflow.as_completed", side_effect=KeyboardInterrupt):
                            workflow.run(run_id)
                result = workflow.status(run_id)
                self.assertEqual(result["tasks"]["a"]["state"], "failed")
                self.assertEqual(result["tasks"]["after"]["state"], "pending")
                self.assertEqual(result["events"][-1]["detail"]["reason"], "INTERRUPTED")
                self.assertEqual(workflow.run(run_id), "stopped")

    def test_security_replan_carries_baseline_and_invalidates_clarification(self):
        initial, revised = security_plan(), security_plan(True, with_notes=True)
        checks = {task["check"]: lambda _: EVIDENCE for task in initial["tasks"] + revised["tasks"] if task["kind"] == "check"}
        with closing(Workflow(":memory:", checks)) as workflow:
            run = workflow.create(initial)
            run_id = run["id"]
            self.assertEqual(workflow.run(run_id), "awaiting_approval")
            subject = workflow.status(run_id)["tasks"]["scope.clarify"]["subject"]
            with self.assertRaisesRegex(ValueError, "security-replan"):
                workflow.decide(run_id, "scope.clarify", subject, True, SIMULATED)
            with self.assertRaisesRegex(ValueError, "scope decision"):
                workflow.replan(run_id, revised, gate_id="scope.clarify", subject=subject, source="")
            update = workflow.replan(run_id, revised, gate_id="scope.clarify", subject=subject, source=SIMULATED)
            self.assertNotEqual(update["revision"], run["revision"])
            self.assertEqual(update["carried"], ["baseline.snapshot"])
            self.assertEqual(workflow.run(run_id), "awaiting_approval")
            tasks = workflow.status(run_id)["tasks"]
            self.assertEqual(tasks["baseline.snapshot"]["attempts"], 1)
            self.assertEqual(tasks["config.apply"]["attempts"], 0)
            with self.assertRaisesRegex(ValueError, "not awaiting"):
                workflow.decide(run_id, "design.approval", subject, True, SIMULATED)
            event = next(item for item in workflow.status(run_id)["events"] if item["event"] == "plan.revised")
            self.assertEqual(event["detail"]["invalidated"], ["scope.propose", "scope.clarify"])

    def test_scenario_handlers_require_approval_before_side_effects(self):
        unused = Path("/unused")
        for create, demo, operations, code in (
            (security_checks, security_plan(True), ["security-config", "security-apply", "security-maven"], "DESIGN_NOT_APPROVED"),
            (brownfield_checks, brownfield_plan(), ["brownfield-verify"], "SCHEMA_NOT_APPROVED"),
            (greenfield_checks, greenfield_plan(), ["greenfield-generate", "greenfield-maven"], "DESIGN_NOT_APPROVED"),
        ):
            handlers = create(unused, unused, agent=lambda *_: self.fail("Agent must wait for approval"))
            for operation in operations:
                with self.subTest(operation=operation), self.assertRaises(TaskError) as error:
                    handlers[operation](TaskContext(str(uuid4()), {}, 1, str(uuid4()), demo, "", {}))
                self.assertEqual(error.exception.code, code)

    def test_brownfield_retry_requires_verified_restoration_and_stops_after_one(self):
        def failed(_):
            raise TaskError("Validation failed", detail={"restored": True})

        with closing(Workflow(":memory:", {"verify": failed})) as workflow:
            run_id = workflow.create(plan(gate("schema.approval"), check("validation.maven", "verify", "schema.approval"),
                                          scenario="url-expiration"))["id"]
            with self.assertRaisesRegex(ValueError, "verified brownfield restore"):
                workflow.retry_restored_brownfield(run_id)
            self._approve(workflow, run_id, "schema.approval")
            self.assertEqual(workflow.run(run_id), "stopped")
            self.assertEqual(workflow.retry_restored_brownfield(run_id)["state"], "pending")
            self.assertEqual(workflow.run(run_id), "stopped")
            with self.assertRaisesRegex(ValueError, "verified brownfield restore"):
                workflow.retry_restored_brownfield(run_id)

    def test_brownfield_stops_if_any_candidate_file_changed_after_schema_approval(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            state = root / ".orchestrator"
            hashes = {}
            for relative in CHANGED:
                data = MIGRATION if relative == V2 else relative
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data, encoding="utf-8")
                hashes[relative] = digest(data)
            states = {"schema.approval": {"state": "approved"}}
            context = TaskContext(str(uuid4()), {}, 1, str(uuid4()), brownfield_plan(with_notes=True), "", states)
            artifacts = Artifacts(state)
            states["baseline.snapshot"] = {"evidence": artifacts.write(context, "baseline.json", {"tree": "fixture"})}
            states["schema.propose"] = {"evidence": artifacts.write(context, "schema-review.json", {"candidateHashes": hashes})}
            (root / CHANGED[-1]).write_text("Changed after review", encoding="utf-8")
            with self.assertRaises(TaskError) as error:
                brownfield_checks(root, state)["brownfield-verify"](context)
            self.assertEqual(error.exception.code, "SCHEMA_CANDIDATE_CHANGED")
            self.assertFalse(artifacts.checkout(context).exists())

    def test_greenfield_source_policy_allows_uri_parsing_and_rejects_network_types(self):
        header = "package com.example.urlshortener.service;\n"
        _verify_source(header + "import java.net.URI;\nclass UrlValidator {}", "service/UrlValidator")
        for name in ("java.net.URL", "java.net.URLConnection", "java.net.HttpURLConnection", "java.net.ServerSocket",
                     "java.net.*", "javax.net.SocketFactory", "javax.net.ssl.HttpsURLConnection",
                     "java.nio.channels.SocketChannel", "org.springframework.web.client.RestClient"):
            with self.subTest(name=name), self.assertRaises(TaskError) as error:
                _verify_source(header + f"import {name};\nclass UrlValidator {{}}", "service/UrlValidator")
            self.assertEqual(error.exception.code, "SOURCE_SCOPE")
        source = header + "import java.net.URI;\nclass UrlValidator { void parse(URI input) { input.toURL(); } }"
        with self.assertRaises(TaskError) as error:
            _verify_source(source, "service/UrlValidator")
        self.assertEqual(error.exception.code, "SOURCE_SCOPE")

    def test_greenfield_repair_repeats_review_and_stops_after_one(self):
        def failed(context):
            diagnostic = {"path": f"{context.run_id}/compile-diagnostic.json", "sha256": digest("original diagnostic")}
            raise TaskError("Compilation failed", detail={"repairDiagnostic": diagnostic})

        checks = {"draft": lambda _: EVIDENCE, "review": lambda _: EVIDENCE, "tests": failed}
        with closing(Workflow(":memory:", checks)) as workflow:
            run_id = workflow.create(plan(gate("design.approval"), check("generate", "draft", "design.approval"),
                                          check("source-review", "review", "generate"), check("maven", "tests", "source-review"),
                                          scenario="basic-url-shortener"))["id"]
            with self.assertRaisesRegex(ValueError, "failed Maven verification"):
                workflow.retry_greenfield(run_id)
            self._approve(workflow, run_id, "design.approval")
            self.assertEqual(workflow.run(run_id), "stopped")
            self.assertEqual(workflow.retry_greenfield(run_id)["state"], "pending")
            evidence = workflow.status(run_id)["tasks"]["maven"]["evidence"]
            self.assertEqual(evidence[0]["sha256"], digest("original diagnostic"))
            self.assertEqual(workflow.run(run_id), "stopped")
            self.assertEqual(workflow.status(run_id)["tasks"]["source-review"]["attempts"], 2)
            with self.assertRaisesRegex(ValueError, "failed Maven verification"):
                workflow.retry_greenfield(run_id)

    def test_greenfield_rejects_changed_compiler_diagnostic_before_repair(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            artifacts = Artifacts(root / ".orchestrator")
            states = {"design.approval": {"state": "approved"}, "generate": {"attempts": 2}, "maven": {}}
            context = TaskContext(str(uuid4()), {}, 2, str(uuid4()), greenfield_plan(with_notes=True), "", states)
            states["generate"]["evidence"] = artifacts.write(context, "generated-sources.json", {})
            states["maven"]["evidence"] = artifacts.write(context, "compile-diagnostic.json", {"errors": ["original"]})
            (artifacts.directory(context) / "compile-diagnostic.json").write_text('{"errors":["changed"]}', encoding="utf-8")
            checks = greenfield_checks(root, artifacts.state_dir, agent=lambda *_: self.fail("Agent must not repair changed evidence"))
            with self.assertRaisesRegex(ValueError, "evidence hash does not match"):
                checks["greenfield-generate"](context)

    def test_each_demo_requires_design_and_release_approval_with_hash_checked_notes(self):
        for demo in (greenfield_plan(with_notes=True), brownfield_plan(with_notes=True), security_plan(True, with_notes=True)):
            for passing_docs in (True, False):
                with self.subTest(scenario=demo["scenario"], passing_docs=passing_docs), TemporaryDirectory() as directory:
                    root = Path(directory).resolve()
                    state = root / ".orchestrator"
                    artifacts = Artifacts(state)
                    handlers = build_checks(root, state)
                    docs = ["README.md", "SYSTEM_DESIGN.md", "ORCHESTRATION.md", "ENGINEERING_SUMMARY.md"]
                    for doc in docs if passing_docs else docs[:-1]:
                        (root / doc).write_text(doc, encoding="utf-8")
                    review_id = demo["tasks"][-2]["dependsOn"][0]
                    review = next(task for task in demo["tasks"] if task["id"] == review_id)
                    test_id = review["dependsOn"][0]
                    test = next(task for task in demo["tasks"] if task["id"] == test_id)
                    checks = {task["check"]: lambda _: EVIDENCE for task in demo["tasks"] if task["kind"] == "check"}
                    checks["release-notes"] = handlers["release-notes"]
                    checks[review["check"]] = lambda ctx: artifacts.write(ctx, "review.json", {"disposition": "pass"})
                    checks[test["check"]] = lambda ctx: artifacts.write(ctx, "verification.json", {
                        "unitTests": 1, "integrationTests": 1, "exit": 0,
                    })
                    with closing(Workflow(":memory:", checks)) as workflow:
                        run_id = workflow.create(demo)["id"]
                        first = next(task["id"] for task in demo["tasks"] if task["kind"] == "approval")
                        self._approve(workflow, run_id, first)
                        if not passing_docs:
                            self.assertEqual(workflow.run(run_id), "stopped")
                            self.assertEqual(workflow.status(run_id)["tasks"]["release.approval"]["state"], "pending")
                        else:
                            self._approve(workflow, run_id, "release.approval")
                            self.assertTrue((state / run_id / "release-notes.json").is_file())
                            self.assertEqual(workflow.run(run_id), "complete")

    def _approve(self, workflow, run_id, gate_id):
        self.assertEqual(workflow.run(run_id), "awaiting_approval")
        subject = workflow.status(run_id)["tasks"][gate_id]["subject"]
        with self.assertRaisesRegex(ValueError, "not awaiting"):
            workflow.decide(run_id, gate_id, "bad-subject", True, SIMULATED)
        with self.assertRaisesRegex(ValueError, "decision source"):
            workflow.decide(run_id, gate_id, subject, True)
        self.assertEqual(workflow.decide(run_id, gate_id, subject, True, SIMULATED), "approved")


class CompatibilityTests(unittest.TestCase):
    def test_all_plan_hashes_equal_the_node_versions(self):
        for demo, old_hash in (
            (greenfield_plan(), "cbbd45053f928a394bb82397d51dc49db1341d3cca2cb5e4c603bea2ec1f0f01"),
            (greenfield_plan(with_notes=True), "adad968b1cf945121f2ead45c99446e955d5d4bce7d903bb59ba1849f103b755"),
            (brownfield_plan(), "6db32f1fad09599c4f9885573acd4722956718789052166b5925537830826e9a"),
            (brownfield_plan(with_notes=True), "85aa6bfad22421e0ed089ba7e71c224f2375f659ebff3ed9f268f136e4c6d73b"),
            (security_plan(), "4e7b05542b0fa6e818dfc6577a82f0a7394105e5246f33c4d4d4aacc3b459bc3"),
            (security_plan(True), "5df63484c4d5b422630839f1d3b90264947d7368a715d6928e405b35118b62db"),
            (security_plan(True, with_notes=True), "ba6a002289f3aced597c624d9f421fe709d6dd4d54a9ce210616611cf266b25d"),
        ):
            with self.subTest(scenario=demo["scenario"], tasks=len(demo["tasks"])):
                self.assertEqual(digest(json_text(demo)), old_hash)

    def test_metrics_keep_counts_and_strip_private_details(self):
        def event(second, kind, task=None, **detail):
            return {"at": datetime.fromtimestamp(second, timezone.utc).isoformat(), "event": kind, "task": task, "detail": detail}

        run = {"id": "demo", "revision": "rev", "scenario": "url-expiration", "tasks": {
            "validation.maven": {"state": "succeeded", "evidence": EVIDENCE}, "release.approval": {"state": "approved"},
        }, "events": [
            event(1, "plan.created"), event(2, "attempt.failed", "validation.maven", restored=True, logs="private log"),
            event(3, "attempt.started", "validation.maven", attempt=2, attemptId="second"),
            event(7, "attempt.succeeded", "validation.maven", attemptId="second", exit=0, unitTests=1, integrationTests=2),
            event(11, "gate.approved", "release.approval", revision="rev", subject="subject", source="private decision"),
        ]}
        waiting = {**run, "id": "waiting", "tasks": {"release.approval": {"state": "awaiting_approval"}}, "events": []}
        stopped = {**waiting, "id": "stopped", "tasks": {"validation.maven": {"state": "failed"}}}
        report = report_runs([run, waiting, stopped])
        self.assertEqual(report["metrics"], {
            "releaseSuccess": {"matching": 1, "total": 2, "percent": 50},
            "runRetryFrequency": {"matching": 1, "total": 3, "percent": 33.3},
            "verifiedCheckoutRollbackFrequency": {"matching": 1, "total": 3, "percent": 33.3},
            "timeToRecovery": {"samples": 1, "meanSeconds": 5},
            "endToEndReleaseLatency": {"samples": 1, "meanSeconds": 10},
        })
        self.assertEqual(report["runs"][0]["validation"]["integrationTests"], 2)
        self.assertNotIn("private", json_text(report))
        self.assertEqual(report_runs([waiting])["metrics"]["timeToRecovery"], {"samples": 0, "meanSeconds": None})

    def test_process_communicates_and_enforces_output_and_time_limits(self):
        result = run_process(sys.executable, ["-c", "import sys; data=sys.stdin.read(); sys.stdout.write(data); sys.stderr.write(data)"],
                             cwd=Path.cwd(), input_text="hello\n", capture_stderr=True)
        self.assertEqual((result.exit, result.stdout, result.stderr), (0, "hello\n", "hello\n"))
        for code, program, timeout in (("OUTPUT_LIMIT", "print('a' * 1048576)", 5), ("TIMEOUT", "import time; time.sleep(5)", 0.1)):
            with self.subTest(code=code), self.assertRaises(TaskError) as error:
                run_process(sys.executable, ["-c", program], cwd=Path.cwd(), timeout=timeout)
            self.assertEqual(error.exception.code, code)

    def test_codex_reply_checks_the_schema_and_rejects_tool_use(self):
        events = [{"type": "thread.started", "thread_id": "fixture"},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": '{"plan":"draft"}'}},
                  {"type": "turn.completed"}]
        encode = lambda: "\n".join(map(json_text, events))
        value, detail = parse_reply(encode(), "planner", {"plan": STRING}, 100)
        self.assertEqual(value, {"plan": "draft"})
        self.assertEqual(detail["adapter"], "codex-cli")
        with self.assertRaises(TaskError) as error:
            parse_reply(encode(), "planner", {"different": STRING}, 100)
        self.assertEqual(error.exception.code, "CODEX_CONTRACT")
        events.insert(1, {"type": "item.completed", "item": {"type": "command_execution"}})
        with self.assertRaises(TaskError) as error:
            parse_reply(encode(), "planner", {"plan": STRING}, 100)
        self.assertEqual(error.exception.code, "CODEX_TOOL_EVENT")
