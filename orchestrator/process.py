"""Run fixed commands with a limited environment, output, and lifetime."""

from dataclasses import dataclass
import os
import selectors
import signal
import subprocess
from time import monotonic
from typing import Optional

from .workflow import TaskError


OUTPUT_LIMIT = 1024 * 1024
STDERR_LIMIT = 32 * 1024
HOST_KEYS = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "JAVA_HOME", "CODEX_HOME")


@dataclass(frozen=True)
class ProcessResult:
    exit: Optional[int]
    stdout: str
    stderr: str


def host_env(**extra):
    return {**{key: os.environ[key] for key in HOST_KEYS if os.environ.get(key)}, **extra}


def run_process(command, args, *, cwd, env=None, input_text="", timeout=30, capture_stderr=False):
    if os.name != "posix":
        raise RuntimeError("Command isolation requires a POSIX host")
    deadline = monotonic() + timeout
    child = subprocess.Popen(
        [str(command), *map(str, args)], cwd=cwd, env=host_env() if env is None else env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    with child:
        try:
            stdout, stderr = _communicate(child, input_text, deadline, capture_stderr)
        except BaseException as error:
            # A subprocess may have spawned helpers that still hold its pipes open.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            code = "TIMEOUT" if isinstance(error, subprocess.TimeoutExpired) else getattr(error, "code", None)
            if code in {"TIMEOUT", "OUTPUT_LIMIT"}:
                exit_code = child.returncode
                signal_name = signal.Signals(-exit_code).name if exit_code < 0 else None
                raise TaskError(code, code=code, detail={"command": str(command),
                                "exit": exit_code if exit_code >= 0 else None, "signal": signal_name}) from error
            raise
    return ProcessResult(child.returncode if child.returncode >= 0 else None,
                         stdout.decode("utf-8", errors="replace"), stderr.decode("utf-8", errors="replace"))


def _communicate(child, input_text, deadline, capture_stderr):
    # Drain both streams while sending input so a busy child cannot block on a full pipe.
    pending = memoryview(input_text.encode("utf-8"))
    stdout, stderr = bytearray(), bytearray()
    with selectors.DefaultSelector() as streams:
        streams.register(child.stdout, selectors.EVENT_READ)
        streams.register(child.stderr, selectors.EVENT_READ)
        if pending:
            os.set_blocking(child.stdin.fileno(), False)
            streams.register(child.stdin, selectors.EVENT_WRITE)
        else:
            child.stdin.close()

        while streams.get_map():
            remaining = deadline - monotonic()
            if remaining <= 0 or not (ready := streams.select(remaining)):
                raise subprocess.TimeoutExpired(child.args, 0)
            for key, _ in ready:
                pipe = key.fileobj
                if pipe is child.stdin:
                    try:
                        pending = pending[os.write(key.fd, pending[:65536]):]
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        pending = pending[:0]
                    if not pending:
                        streams.unregister(pipe)
                        pipe.close()
                    continue

                chunk = os.read(key.fd, 65536)
                if not chunk:
                    streams.unregister(pipe)
                    pipe.close()
                elif pipe is child.stdout:
                    if len(stdout) + len(chunk) > OUTPUT_LIMIT:
                        raise TaskError("OUTPUT_LIMIT", code="OUTPUT_LIMIT")
                    stdout.extend(chunk)
                elif capture_stderr:
                    stderr.extend(chunk[:STDERR_LIMIT - len(stderr)])
        child.wait(timeout=max(0, deadline - monotonic()))
    return stdout, stderr
