"""Invoke the Codex CLI with scoped inputs and verify its structured reply."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .process import run_process
from .workflow import TaskError, json_text


STRING = {"type": "string"}
INTEGER = {"type": "integer"}
VERDICT = {"type": "string", "enum": ["pass", "concern"]}


def codex_task(root, role, input_data, properties, *, max_string_length=2000):
    instructions = (root / "agents" / f"{role}.md").read_text(encoding="utf-8")
    with TemporaryDirectory(prefix="shortener-codex-") as scratch:
        schema = {"type": "object", "properties": properties, "additionalProperties": False,
                  "required": list(properties)}
        schema_file = Path(scratch) / "response.schema.json"
        schema_file.write_text(json_text(schema), encoding="utf-8")
        schema_file.chmod(0o600)
        args = [
            "--ask-for-approval", "never", "exec", "--ephemeral", "--ignore-user-config",
            "--skip-git-repo-check", "--sandbox", "read-only", "--disable", "shell_tool",
            "--disable", "unified_exec", "--disable", "plugins", "--disable", "remote_plugin",
            "--disable", "standalone_web_search", "--disable", "skill_search", "--json",
            "--output-schema", schema_file, "--cd", scratch, "-",
        ]
        result = run_process("codex", args, cwd=scratch, timeout=120,
                             input_text=instructions + "\n\nInput:\n" + json_text(input_data))
    if result.exit != 0:
        raise TaskError("Codex task failed", code="CODEX_EXIT", detail={"exit": result.exit, "role": role})
    return parse_reply(result.stdout, role, properties, max_string_length)


def parse_reply(stdout, role, properties, max_string_length):
    events = [json.loads(line) for line in stdout.splitlines()]
    items = [event["item"] for event in events if event.get("type") == "item.completed"]
    if any(item.get("type") not in {"reasoning", "agent_message"} for item in items):
        raise TaskError("Unexpected agent tool use", code="CODEX_TOOL_EVENT")

    thread = next((event.get("thread_id") for event in events if event.get("type") == "thread.started"), None)
    completion = next((event for event in events if event.get("type") == "turn.completed"), None)
    raw = next((item.get("text") for item in reversed(items) if item.get("type") == "agent_message"), None)
    if not thread or not completion or not raw:
        raise TaskError("Incomplete Codex event stream", code="CODEX_INCOMPLETE")

    value = json.loads(raw)
    fields = value if isinstance(value, dict) else {}
    invalid = [key for key, contract in properties.items() if not _matches(fields.get(key), contract, max_string_length)]
    if invalid or fields.keys() != properties.keys():
        raise TaskError("Invalid role output", code="CODEX_CONTRACT",
                        detail={"role": role, "thread": thread, "invalidFields": invalid})

    detail = {"role": role, "adapter": "codex-cli", "thread": thread, "exit": 0}
    if "usage" in completion:
        detail["usage"] = completion["usage"]
    return value, detail


def _matches(value, contract, limit):
    if "enum" in contract and value not in contract["enum"]:
        return False
    kind = contract["type"]
    if kind == "integer":
        return type(value) is int and abs(value) < 2**53
    if kind == "string":
        return isinstance(value, str) and 0 < len(value.encode("utf-16-le")) // 2 < limit
    if kind == "array":
        return isinstance(value, list) and 0 < len(value) < 12 and all(
            _matches(item, contract["items"], limit) for item in value
        )
    return False
