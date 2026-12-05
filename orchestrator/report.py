"""Export metrics and review evidence for selected demo runs."""

from datetime import datetime, timezone
from math import floor


EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _milliseconds(timestamp):
    delta = datetime.fromisoformat(timestamp.replace("Z", "+00:00")) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000


def _round_tenth(number):
    tenths = floor(number * 10 + 0.5)
    return tenths // 10 if tenths % 10 == 0 else tenths / 10


def _rate(matching, total):
    return {"matching": matching, "total": total, "percent": _round_tenth(matching * 100 / total) if total else None}


def _mean_duration(milliseconds):
    count = len(milliseconds)
    return {"samples": count, "meanSeconds": _round_tenth(sum(milliseconds) / count / 1000) if count else None}


def _extract_attempts(events):
    attempts, open_failures, recoveries = {}, {}, []
    for event in events:
        kind, task, at, detail = (event[key] for key in ("event", "task", "at", "detail"))
        attempt_id = detail.get("attemptId")
        if kind == "attempt.started":
            attempts[attempt_id] = {"id": attempt_id, "task": task, "attempt": detail["attempt"], "startedAt": at}
        elif kind.startswith("attempt.") and attempt_id in attempts:
            record = attempts[attempt_id]
            record.update(finishedAt=at, result=kind.removeprefix("attempt."))
            if type(detail.get("exit")) is int:
                record["exit"] = detail["exit"]
            if detail.get("restored") is True:
                record["checkoutRestored"] = True

        if kind in {"attempt.failed", "attempt.retry"}:
            open_failures.setdefault(task, _milliseconds(at))
        elif kind == "attempt.succeeded" and task in open_failures:
            recoveries.append(_milliseconds(at) - open_failures.pop(task))
    return list(attempts.values()), recoveries


def _summarize_run(run):
    events, tasks, revision = run["events"], run["tasks"], run["revision"]
    attempts, recoveries = _extract_attempts(events)
    created = next((event for event in events if event["event"] == "plan.created"), None)
    release = next((event for event in reversed(events) if event["event"] == "gate.approved"
                    and event["task"] == "release.approval" and event["detail"].get("revision") == revision), None)
    states = {task["state"] for task in tasks.values()}
    stopped = bool(states & {"failed", "rejected"})
    approved = release is not None and states <= {"approved", "succeeded"}
    maven = next((event for event in reversed(events) if event["event"] == "attempt.succeeded"
                  and event["task"] in {"maven", "validation.maven"} and event["detail"].get("exit") == 0
                  and tasks.get(event["task"], {}).get("state") == "succeeded"), None)
    validation = None
    if maven:
        validation = {key: maven["detail"][key] for key in ("unitTests", "integrationTests", "exit") if key in maven["detail"]}
        validation["report"] = tasks[maven["task"]]["evidence"][0]
    latency = _milliseconds(release["at"]) - _milliseconds(created["at"]) if created and approved else None

    record = {
        "id": run["id"], "scenario": run["scenario"], "revision": revision,
        "outcome": "release-approved" if approved else "stopped" if stopped else "in-progress",
        "liveCodexTasks": list(dict.fromkeys(event["task"] for event in events if event["event"] == "attempt.succeeded"
                                             and event["detail"].get("adapter") == "codex-cli")),
        "attempts": attempts,
        "approvals": [{**{key: event[key] for key in ("event", "task", "at")},
                       **{key: event["detail"][key] for key in ("revision", "subject") if key in event["detail"]}}
                      for event in events if event["event"] in {"gate.approved", "scope.selected"}],
        "replans": [{"at": event["at"], **{key: event["detail"][key] for key in ("from", "to", "carried", "invalidated")}}
                    for event in events if event["event"] == "plan.revised"],
        "validation": validation,
        "retried": any(attempt["attempt"] > 1 for attempt in attempts),
        "checkoutRestored": any(event["event"] == "attempt.failed" and event["detail"].get("restored") is True for event in events),
        "recoveredIncidents": len(recoveries),
        "releaseLatencySeconds": None if latency is None else _round_tenth(latency / 1000),
    }
    return record, recoveries, latency


def report_runs(runs):
    summaries = [_summarize_run(run) for run in runs]
    records = [record for record, _, _ in summaries]
    approved = sum(record["outcome"] == "release-approved" for record in records)
    terminal = sum(record["outcome"] != "in-progress" for record in records)
    return {"metrics": {
        "releaseSuccess": _rate(approved, terminal),
        "runRetryFrequency": _rate(sum(record["retried"] for record in records), len(records)),
        "verifiedCheckoutRollbackFrequency": _rate(sum(record["checkoutRestored"] for record in records), len(records)),
        "timeToRecovery": _mean_duration([duration for _, recoveries, _ in summaries for duration in recoveries]),
        "endToEndReleaseLatency": _mean_duration([latency for _, _, latency in summaries if latency is not None]),
    }, "runs": records}
