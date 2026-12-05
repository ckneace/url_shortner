"""Schedule approved checks and persist their state and evidence in SQLite."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import sqlite3
from uuid import uuid4


TASK_ID = re.compile(r"[a-z][a-z0-9.-]{0,63}")
RUN_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
COMPLETED = {"succeeded", "approved"}
MAX_PARALLEL_CHECKS = 2
DEMOS = {"creation-rate-limit", "url-expiration", "basic-url-shortener"}


class TaskError(RuntimeError):
    """A check failure with safe fields for the event log."""

    def __init__(self, message, *, code=None, detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


@dataclass(frozen=True)
class TaskContext:
    run_id: str
    task: dict
    attempt: int
    attempt_id: str
    plan: dict
    revision: str
    states: dict


def json_text(value, *, indent=None):
    # Keep the original compact JSON format so existing plan digests still match.
    separators = (",", ":") if indent is None else (",", ": ")
    return json.dumps(value, ensure_ascii=False, separators=separators, indent=indent, allow_nan=False)


def digest(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def check(task_id, name, *dependencies):
    return {"id": task_id, "kind": "check", "check": name, "dependsOn": list(dependencies)}


def gate(task_id, *dependencies):
    return {"id": task_id, "kind": "approval", "dependsOn": list(dependencies)}


def release_tasks(review, with_notes):
    if not with_notes:
        return [gate("release.approval", review)]
    return [check("release.notes", "release-notes", review), gate("release.approval", "release.notes")]


def has_release_notes(plan):
    return any(task["id"] == "release.notes" for task in plan["tasks"])


def validate_plan(plan, checks):
    if (not isinstance(plan, dict) or plan.get("schemaVersion") != 1
            or plan.get("schemaVersion") is True or not isinstance(plan.get("scenario"), str)
            or not isinstance(plan.get("tasks"), list) or not 1 <= len(plan["tasks"]) <= 100):
        raise ValueError("Expected a version 1 plan with a scenario and 1–100 tasks")

    tasks = {}
    for task in plan["tasks"]:
        if not isinstance(task, dict):
            raise ValueError("Expected an object for each task")
        task_id, dependencies = task.get("id"), task.get("dependsOn")
        if (not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id) or task_id in tasks
                or not isinstance(dependencies, list) or any(not isinstance(dep, str) for dep in dependencies)
                or len(dependencies) != len(set(dependencies))):
            raise ValueError("Invalid or duplicate task ID or dependencies")
        supported = task.get("kind") == "approval" or (
            task.get("kind") == "check" and isinstance(task.get("check"), str) and task["check"] in checks
        )
        if not supported:
            raise ValueError("Unsupported task kind or check")
        tasks[task_id] = task

    visiting, visited = set(), set()

    def visit(task_id):
        if task_id in visiting:
            raise ValueError("Dependency cycle")
        if task_id in visited:
            return
        if task_id not in tasks:
            raise ValueError("Unknown dependency")
        visiting.add(task_id)
        for dependency in tasks[task_id]["dependsOn"]:
            visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in tasks:
        visit(task_id)


class Workflow:
    def __init__(self, path, checks):
        self.checks = dict(checks)
        self.db = sqlite3.connect(path, timeout=2, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, revision TEXT NOT NULL, plan TEXT NOT NULL,
                states TEXT NOT NULL, owner TEXT
            ) STRICT;
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL, at TEXT NOT NULL,
                event TEXT NOT NULL, task TEXT, detail TEXT NOT NULL
            ) STRICT;
        """)

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _event(self, run_id, event, task=None, **detail):
        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.db.execute(
            "INSERT INTO events (run_id, at, event, task, detail) VALUES (?, ?, ?, ?, ?)",
            (run_id, timestamp, event, task, json_text(detail)),
        )

    def create(self, plan):
        validate_plan(plan, self.checks)
        run_id = str(uuid4())
        encoded = json_text(plan)
        revision = digest(encoded)
        with self._transaction():
            self.db.execute(
                "INSERT INTO runs (id, revision, plan, states) VALUES (?, ?, ?, ?)",
                (run_id, revision, encoded, json_text(self._pending_states(plan))),
            )
            self._event(run_id, "plan.created", revision=revision)
        return {"id": run_id, "revision": revision}

    def read(self, run_id):
        row = self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown run")
        return dict(row, plan=json.loads(row["plan"]), states=json.loads(row["states"]))

    def _save(self, run):
        self.db.execute("UPDATE runs SET states = ?, owner = ? WHERE id = ?",
                        (json_text(run["states"]), run["owner"], run["id"]))

    def decide(self, run_id, task_id, subject, approve, source=None):
        with self._transaction():
            run = self.read(run_id)
            if run["owner"]:
                raise ValueError("Wait for dispatch to finish before recording a decision")
            pending = run["states"].get(task_id, {})
            if pending.get("state") != "awaiting_approval" or pending.get("subject") != subject:
                raise ValueError("The gate is not awaiting a decision for that subject")
            scenario = run["plan"]["scenario"]
            if scenario in DEMOS and not (source or "").strip():
                raise ValueError("Record the human decision source for this scenario")
            if scenario == "creation-rate-limit" and task_id == "scope.clarify" and approve:
                raise ValueError("Use security-replan to record the selected scope")
            decision = "approved" if approve else "rejected"
            pending["state"] = decision
            self._save(run)
            detail = {} if source is None else {"source": source}
            self._event(run_id, "gate." + decision, task_id, subject=subject, revision=run["revision"], **detail)
        return decision

    def replan(self, run_id, plan, *, gate_id, subject, source):
        validate_plan(plan, self.checks)
        with self._transaction():
            run = self.read(run_id)
            waiting = run["states"].get(gate_id, {})
            if (run["owner"] or waiting.get("state") != "awaiting_approval"
                    or waiting.get("subject") != subject or not (source or "").strip()):
                raise ValueError("The scope decision must match the waiting gate")
            encoded = json_text(plan)
            revision = digest(encoded)
            if run["revision"] == revision or run["plan"]["scenario"] != plan["scenario"]:
                raise ValueError("Expected a changed plan for the same scenario")
            before = {task["id"]: task for task in run["plan"]["tasks"]}
            states = self._pending_states(plan)
            carried = []
            for task in plan["tasks"]:
                task_id = task["id"]
                previous = run["states"].get(task_id, {})
                # A completed root check can be reused if its definition is identical.
                if (task["kind"] == "check" and not task["dependsOn"] and previous.get("state") == "succeeded"
                        and json_text(task) == json_text(before.get(task_id))):
                    carried.append(task_id)
                    states[task_id] = previous
            self.db.execute("UPDATE runs SET plan = ?, revision = ?, states = ? WHERE id = ?",
                            (encoded, revision, json_text(states), run_id))
            self._event(run_id, "scope.selected", gate_id, subject=subject, revision=run["revision"], source=source,
                        proposal=run["states"].get("scope.propose", {}).get("evidence", []))
            lineage = {"from": run["revision"], "to": revision, "priorPlan": run["plan"], "carried": carried,
                       "invalidated": [task_id for task_id in before if task_id not in carried]}
            self._event(run_id, "plan.revised", **lineage)
        return {"id": run_id, "revision": revision, "carried": carried}

    @staticmethod
    def _pending_states(plan):
        return {task["id"]: {"state": "pending", "attempts": 0} for task in plan["tasks"]}

    def retry_restored_brownfield(self, run_id):
        with self._transaction():
            run = self.read(run_id)
            states = run["states"]
            task = states.get("validation.maven", {})
            failed = self.db.execute("""
                SELECT detail FROM events WHERE run_id = ? AND task = ?
                AND event = 'attempt.failed' ORDER BY seq DESC LIMIT 1
            """, (run_id, "validation.maven")).fetchone()
            if (run["owner"] or run["plan"]["scenario"] != "url-expiration"
                    or states.get("schema.approval", {}).get("state") != "approved"
                    or task.get("state") != "failed" or task.get("attempts") != 1
                    or failed is None or json.loads(failed["detail"]).get("restored") is not True):
                raise ValueError("One retry is available only after a verified brownfield restore")
            task["state"] = "pending"
            self._save(run)
            self._event(run_id, "recovery.retry_authorized", "validation.maven", previousAttempt=task["attempts"])
        return {"state": "pending"}

    def retry_greenfield(self, run_id):
        with self._transaction():
            run = self.read(run_id)
            states = run["states"]
            generate, review, maven = (states.get(name, {}) for name in ("generate", "source-review", "maven"))
            if (run["owner"] or run["plan"]["scenario"] != "basic-url-shortener"
                    or states.get("design.approval", {}).get("state") != "approved"
                    or generate.get("state") != "succeeded" or review.get("state") != "succeeded"
                    or maven.get("state") != "failed" or maven.get("attempts") != 1):
                raise ValueError("One greenfield repair is available after failed Maven verification")
            failed = self.db.execute("""
                SELECT detail FROM events WHERE run_id = ? AND task = 'maven'
                AND event = 'attempt.failed' ORDER BY seq DESC LIMIT 1
            """, (run_id,)).fetchone()
            diagnostic = json.loads(failed["detail"]).get("repairDiagnostic") if failed else None
            if (not isinstance(diagnostic, dict) or diagnostic.get("path") != f"{run_id}/compile-diagnostic.json"
                    or not re.fullmatch(r"[a-f0-9]{64}", diagnostic.get("sha256", ""))):
                raise ValueError("Repair requires the recorded compiler diagnostic. Start a new run if it is missing.")
            self._event(run_id, "recovery.greenfield_repair", "generate", original=generate.get("evidence"),
                        review=review.get("evidence"), revision=run["revision"], diagnostic=diagnostic)
            maven["evidence"] = [diagnostic]
            for task in (generate, review, maven):
                task["state"] = "pending"
            self._save(run)
        return {"state": "pending"}

    @contextmanager
    def _lease(self, run_id):
        owner = str(uuid4())
        with self._transaction():
            run = self.read(run_id)
            if run["owner"]:
                raise ValueError("Run is leased by another invocation or an interrupted process")
            run["owner"] = owner
            self._save(run)
        try:
            yield
        finally:
            with self._transaction():
                run = self.read(run_id)
                if run["owner"] == owner:
                    run["owner"] = None
                    self._save(run)

    def run(self, run_id):
        with self._lease(run_id):
            try:
                return self._dispatch(run_id)
            except BaseException:
                self._stop_interrupted_checks(run_id)
                raise

    def _dispatch(self, run_id):
        # The coordinator thread alone writes SQLite. Independent checks can run in parallel.
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CHECKS) as pool:
            while True:
                run = self.read(run_id)
                states = run["states"]
                statuses = {task["state"] for task in states.values()}
                if statuses & {"failed", "rejected"}:
                    return "stopped"
                if statuses <= COMPLETED:
                    return "complete"
                if "awaiting_approval" in statuses:
                    return "awaiting_approval"

                ready = [task for task in run["plan"]["tasks"] if states[task["id"]]["state"] == "pending"
                         and all(states[dependency]["state"] in COMPLETED for dependency in task["dependsOn"])]
                if not ready:
                    raise RuntimeError("No eligible task")
                gates = [task for task in ready if task["kind"] == "approval"]
                if gates:
                    self._pause_for_approval(run, gates)
                    return "awaiting_approval"

                futures = {}
                for task in ready[:MAX_PARALLEL_CHECKS]:
                    context = self._start_check(run_id, task)
                    futures[pool.submit(self.checks[task["check"]], context)] = context
                for future in as_completed(futures):
                    self._finish_check(futures[future], future)

    def _stop_interrupted_checks(self, run_id):
        with self._transaction():
            run = self.read(run_id)
            interrupted = [(task_id, state) for task_id, state in run["states"].items() if state["state"] == "running"]
            for task_id, state in interrupted:
                started = self.db.execute("""
                    SELECT detail FROM events WHERE run_id = ? AND task = ?
                    AND event = 'attempt.started' ORDER BY seq DESC LIMIT 1
                """, (run_id, task_id)).fetchone()
                state["state"] = "failed"
                self._event(run_id, "attempt.failed", task_id, reason="INTERRUPTED", **json.loads(started["detail"]))
            if interrupted:
                self._save(run)

    def _pause_for_approval(self, run, gates):
        with self._transaction():
            for task in gates:
                task_id = task["id"]
                subject = digest(json_text([run["revision"], task_id, run["states"]]))
                run["states"][task_id].update(state="awaiting_approval", subject=subject)
                self._event(run["id"], "gate.waiting", task_id, subject=subject)
            self._save(run)

    def _start_check(self, run_id, task):
        with self._transaction():
            run = self.read(run_id)
            progress = run["states"][task["id"]]
            progress["attempts"] += 1
            progress["state"] = "running"
            context = TaskContext(run_id, task, progress["attempts"], str(uuid4()),
                                  run["plan"], run["revision"], run["states"])
            self._save(run)
            self._event(run_id, "attempt.started", task["id"], attemptId=context.attempt_id, attempt=context.attempt)
        return context

    def _finish_check(self, context, future):
        state = "succeeded"
        try:
            result = future.result()
            evidence, detail = (result, {}) if isinstance(result, list) else (result["evidence"], result.get("detail", {}))
            if not isinstance(evidence, list) or not evidence or not all(
                isinstance(item, dict) and isinstance(item.get("path"), str)
                and isinstance(item.get("sha256"), str) and re.fullmatch(r"[a-f0-9]{64}", item["sha256"])
                for item in evidence
            ):
                raise ValueError("Invalid check output")
        except Exception as error:
            code = getattr(error, "code", None)
            if context.attempt == 1 and code == "EBUSY" and context.task["check"] != "security-apply":
                state = "pending"
            else:
                state = "failed"
            detail = {"reason": code or "INVALID_CHECK_OUTPUT", **getattr(error, "detail", {})}
        with self._transaction():
            run = self.read(context.run_id)
            progress = run["states"][context.task["id"]]
            progress["state"] = state
            if state == "succeeded":
                progress["evidence"] = evidence
            self._save(run)
            event = "attempt.retry" if state == "pending" else "attempt." + state
            self._event(context.run_id, event, context.task["id"],
                        **dict(detail, attemptId=context.attempt_id, attempt=context.attempt))

    def status(self, run_id):
        run = self.read(run_id)
        rows = self.db.execute("SELECT seq, at, event, task, detail FROM events WHERE run_id = ? ORDER BY seq",
                               (run_id,))
        return {"id": run_id, "revision": run["revision"], "tasks": run["states"],
                "events": [dict(row, detail=json.loads(row["detail"])) for row in rows]}
