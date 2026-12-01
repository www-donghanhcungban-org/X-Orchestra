"""Run installed AI CLIs with explicit permissions and bounded subprocess I/O.

This module never loads credentials or calls a model provider over HTTP. The
official CLI owns authentication. Worktrees and permission flags are not a
replacement for an operating-system sandbox; see docs/PROVIDERS.md.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, BinaryIO, Any

if TYPE_CHECKING:
    from .models import AgentSpec


class ProviderError(RuntimeError):
    """A CLI failed, exceeded its limits, or returned an invalid envelope."""


@dataclass
class ProcessResult:
    text: str
    returncode: int
    duration: float
    metadata: dict


_EXECUTABLES = {
    "codex": "codex",
    "claude": "claude",
    "gemini": "gemini",
    "antigravity": "agy",
}
_REQUIRED_FLAGS = {
    "codex": ("--json", "--sandbox", "--color", "--cd"),
    "claude": (
        "--print", "--output-format", "--safe-mode", "--permission-mode",
        "--permission-prompts", "--tools", "--disallowedTools",
    ),
    "gemini": ("--prompt", "--output-format", "--approval-mode"),
    "antigravity": (
        "--input-format", "--output-format", "--mode", "--print-timeout",
        "--disable-slash-commands",
    ),
}
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_TOKEN = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{10,}|gh[pousr]_[A-Za-z0-9_]{10,}|"
    r"github_pat_[A-Za-z0-9_]+|AIza[A-Za-z0-9_-]{20,})"
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|bearer)"
    r"([\s\"':=]+)([A-Za-z0-9._/-]{8,})"
)


def _diagnostic(value: object, limit: int = 500) -> str:
    """Keep error messages small and redact common credential representations."""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, default=str)
    value = _ANSI.sub("", value)
    value = _TOKEN.sub("[redacted]", value)
    value = _SECRET_ASSIGNMENT.sub(r"\1\2[redacted]", value)
    value = " ".join(value.split())
    return value[:limit] + ("…" if len(value) > limit else "")


def _prefix(agent: AgentSpec) -> list[str]:
    if agent.provider not in (*_EXECUTABLES, "command"):
        raise ProviderError(f"Unsupported provider: {agent.provider!r}")
    if agent.provider == "command":
        if agent.command:
            return list(agent.command)
        raise ProviderError(f"Agent {agent.name!r}: command provider needs a nonempty argv list")
    if agent.command:
        raise ProviderError("Only the command provider accepts command argv")
    return [_EXECUTABLES[agent.provider]]


def build_command(
    agent: AgentSpec, prompt: str, cwd: Path, access: str
) -> tuple[list[str], str | None]:
    """Return an argv vector and stdin; never interpolate a shell command.

    Built-in providers resolve their official executable from PATH. Use the
    command provider for an explicitly trusted wrapper or pinned executable.
    Model names and prompts are always data, never shell code.
    """
    if access not in {"read", "write"}:
        raise ProviderError(f"Unsupported access mode: {access!r}")
    argv = _prefix(agent)
    if agent.provider == "command":
        return argv, prompt
    if agent.provider == "codex":
        argv += [
            "-a", "never", "exec", "--sandbox",
            "read-only" if access == "read" else "workspace-write",
            "--json", "--color", "never", "-C", str(cwd),
        ]
        if agent.model:
            argv += ["--model", agent.model]
        return argv + ["-"], prompt
    if agent.provider == "claude":
        argv += [
            "-p", "--output-format", "json", "--safe-mode",
            "--permission-mode", "dontAsk" if access == "read" else "acceptEdits",
            "--permission-prompts", "none", "--disallowedTools", "mcp__*",
            "--tools", "Read,Glob,Grep" if access == "read" else "Read,Glob,Grep,Edit,Write",
        ]
        if agent.model:
            argv += ["--model", agent.model]
        return argv, prompt
    if agent.provider == "gemini":
        argv += [
            "--output-format", "json", "--approval-mode",
            "plan" if access == "read" else "auto_edit",
            "--prompt", "Complete the task supplied on standard input.",
        ]
        if agent.model:
            argv += ["--model", agent.model]
        return argv, prompt
    # Antigravity's plan mode is advisory, not a strict read-only boundary.
    # Stream input avoids OS argv length limits and exposing a prompt in ps.
    argv += [
        "--input-format", "stream-json", "--output-format", "stream-json",
        "--mode", "plan" if access == "read" else "accept-edits",
        "--print-timeout", f"{max(1, math.ceil(agent.timeout))}s",
        "--disable-slash-commands",
    ]
    if agent.model:
        argv += ["--model", agent.model]
    return argv, json.dumps(
        {"event": "user", "message": {"content": prompt}}, ensure_ascii=False
    ) + "\n"


class _OutputLimit(RuntimeError):
    def __init__(self, stream_name: str, limit: int):
        super().__init__(f"{stream_name} exceeded the {limit:,}-byte output limit")


async def _drain(
    stream: asyncio.StreamReader,
    output: BinaryIO | None,
    limit: int,
    stream_name: str,
) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := await stream.read(64 * 1024):
        remaining = limit - size
        accepted = chunk[:remaining]
        if accepted:
            if output is not None:
                output.write(accepted)
                output.flush()
            chunks.append(accepted)
            size += len(accepted)
        if len(chunk) > remaining:
            raise _OutputLimit(stream_name, limit)
    return b"".join(chunks)


async def _feed(proc: asyncio.subprocess.Process, text: str | None) -> None:
    if proc.stdin is None:
        return
    try:
        if text is not None:
            proc.stdin.write(text.encode("utf-8"))
            await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        proc.stdin.close()
        try:
            await proc.stdin.wait_closed()
        except (BrokenPipeError, ConnectionResetError):
            pass


def _spawn_options() -> dict[str, Any]:
    if os.name == "posix":
        return {"start_new_session": True}
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {}


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    """Stop the process group, including children that retain open pipe handles."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=1.5)
        except asyncio.TimeoutError:
            pass
        # A group can outlive its leader, so attempt this even after proc exited.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif os.name == "nt":
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(proc.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(killer.wait(), timeout=5)
        except (OSError, asyncio.TimeoutError):
            if proc.returncode is None:
                proc.kill()
    elif proc.returncode is None:
        proc.kill()
    if proc.returncode is None:
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            # An OS-level uninterruptible process may resist signals. A caller
            # must retain process.json and refuse to blindly restart the task.
            pass


def _open_log(path: Path) -> BinaryIO:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    return os.fdopen(descriptor, "wb", buffering=0)


def _process_record(path: Path, record: dict) -> None:
    """Atomic, owner-readable checkpoint; deliberately excludes argv and input."""
    descriptor, temporary = tempfile.mkstemp(prefix=".process-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _object(raw: str, provider: str) -> dict:
    try:
        value = json.loads(raw.lstrip("\ufeff"))
    except (json.JSONDecodeError, ValueError) as exc:
        raise ProviderError(f"{provider} returned malformed JSON; inspect its stdout log") from exc
    if not isinstance(value, dict):
        raise ProviderError(f"{provider} returned a non-object JSON envelope")
    return value


def _json_lines(raw: str, provider: str) -> list[dict]:
    events = [_object(line, provider) for line in raw.splitlines() if line.strip()]
    if not events:
        raise ProviderError(f"{provider} returned no JSON events")
    return events


def _response(envelope: dict, field: str, provider: str) -> str:
    value = envelope.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ProviderError(f"{provider} returned no nonempty {field!r} text")
    return value


def _decode(provider: str, stdout: str) -> tuple[str, dict]:
    metadata: dict = {"provider": provider}
    if provider == "command":
        return stdout, metadata
    if provider == "claude":
        envelope = _object(stdout, provider)
        if envelope.get("is_error") is True or str(envelope.get("subtype", "")).startswith("error"):
            detail = envelope.get("errors") or envelope.get("error") or envelope.get("result") or "failed result"
            raise ProviderError(f"Claude reported a failed result: {_diagnostic(detail)}")
        if envelope.get("type") not in (None, "result"):
            raise ProviderError("Claude returned an unexpected envelope type")
        if "structured_output" in envelope and envelope["structured_output"] is not None:
            text = json.dumps(envelope["structured_output"], ensure_ascii=False)
        else:
            text = _response(envelope, "result", provider)
        for key in ("session_id", "usage", "total_cost_usd", "permission_denials"):
            if key in envelope:
                metadata[key] = envelope[key]
        return text, metadata
    if provider == "gemini":
        envelope = _object(stdout, provider)
        if "error" in envelope and envelope["error"] is not None:
            raise ProviderError(f"Gemini reported an error: {_diagnostic(envelope['error'])}")
        if "stats" in envelope:
            metadata["stats"] = envelope["stats"]
        return _response(envelope, "response", provider), metadata
    if provider == "antigravity":
        events = _json_lines(stdout, provider)
        results = [event.get("result") for event in events if event.get("event") == "result"]
        if not results or not isinstance(results[-1], dict):
            raise ProviderError("Antigravity returned no result envelope")
        envelope = results[-1]
        if envelope.get("status") != "SUCCESS":
            detail = envelope.get("error") or envelope.get("status") or "missing terminal status"
            raise ProviderError(f"Antigravity reported a failed result: {_diagnostic(detail)}")
        for key in ("conversation_id", "usage", "status"):
            if key in envelope:
                metadata[key] = envelope[key]
        metadata["permission_note"] = "Antigravity plan mode is advisory; permission soft-denials may still exit successfully."
        return _response(envelope, "response", provider), metadata
    events = _json_lines(stdout, provider)
    completed = False
    messages: list[str] = []
    failure: object | None = None
    for event in events:
        event_type = event.get("type")
        if event_type == "thread.started":
            metadata["thread_id"] = event.get("thread_id")
        elif event_type == "turn.started":
            completed = False
            messages = []
        elif event_type == "turn.completed":
            completed = True
            metadata["usage"] = event.get("usage", {})
        elif event_type in {"turn.failed", "error"}:
            failure = event.get("error") or event.get("message") or event_type
        elif event_type == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                if isinstance(item.get("text"), str) and item["text"].strip():
                    messages.append(item["text"])
    if failure is not None:
        raise ProviderError(f"Codex reported an error: {_diagnostic(failure)}")
    if not completed or not messages:
        raise ProviderError("Codex returned no completed turn with a final agent message")
    # Intermediate agent messages are progress updates, not the final contract.
    return messages[-1], metadata


async def run_agent(
    agent: AgentSpec,
    prompt: str,
    cwd: Path,
    access: str,
    stdout_path: Path,
    stderr_path: Path,
    max_output_bytes: int = 2_000_000,
) -> ProcessResult:
    """Run one bounded CLI turn and persist incremental logs and process state."""
    if isinstance(max_output_bytes, bool) or not isinstance(max_output_bytes, int) or max_output_bytes < 1:
        raise ProviderError("max_output_bytes must be a positive integer")
    if not math.isfinite(agent.timeout) or agent.timeout <= 0:
        raise ProviderError("Agent timeout must be a finite positive number")
    cwd, stdout_path, stderr_path = Path(cwd), Path(stdout_path), Path(stderr_path)
    if not cwd.is_dir():
        raise ProviderError(f"Agent working directory does not exist: {cwd}")
    if stdout_path.resolve() == stderr_path.resolve():
        raise ProviderError("stdout and stderr must use different log files")
    argv, stdin = build_command(agent, prompt, cwd, access)
    started = time.monotonic()
    process_path = stdout_path.parent / "process.json"
    proc: asyncio.subprocess.Process | None = None
    record: dict = {}
    tasks: list[asyncio.Task] = []
    outcome = "failed"
    try:
        with _open_log(stdout_path) as stdout_log, _open_log(stderr_path) as stderr_log:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=cwd, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    **_spawn_options(),
                )
            except FileNotFoundError as exc:
                raise ProviderError(
                    f"Agent {agent.name!r}: executable {argv[0]!r} was not found. "
                    "Install its CLI or set command to an installed executable."
                ) from exc
            record = {
                "pid": proc.pid,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "state": "running", "argv0": argv[0],
            }
            _process_record(process_path, record)
            assert proc.stdout is not None and proc.stderr is not None
            tasks = [
                asyncio.create_task(_drain(proc.stdout, stdout_log, max_output_bytes, "stdout")),
                asyncio.create_task(_drain(proc.stderr, stderr_log, max_output_bytes, "stderr")),
                asyncio.create_task(_feed(proc, stdin)),
                asyncio.create_task(proc.wait()),
            ]
            try:
                output = await asyncio.wait_for(asyncio.gather(*tasks), timeout=agent.timeout)
            except asyncio.TimeoutError as exc:
                outcome = "timeout"
                raise ProviderError(f"Agent {agent.name!r} exceeded its {agent.timeout:g}s timeout") from exc
            except _OutputLimit as exc:
                outcome = "output_limit"
                raise ProviderError(f"Agent {agent.name!r}: {exc}") from exc
            raw_stdout = output[0].decode("utf-8", errors="replace")
            raw_stderr = output[1].decode("utf-8", errors="replace")
            if proc.returncode != 0:
                detail = _diagnostic(raw_stderr) or "no diagnostic on stderr; inspect the stdout log"
                hint = ""
                if agent.provider != "command" and any(
                    phrase in detail.lower()
                    for phrase in ("unknown option", "unexpected argument", "unrecognized", "unknown flag")
                ):
                    hint = " Run xorchestra doctor and update the CLI; permission flags are never silently removed."
                raise ProviderError(f"Agent {agent.name!r} exited {proc.returncode}: {detail}{hint}")
            text, metadata = _decode(agent.provider, raw_stdout)
            if raw_stderr.strip():
                metadata["has_stderr"] = True
                # Do not infer task failure from every warning. Preserve evidence
                # and make likely permission denials visible to the coordinator.
                lowered = raw_stderr.lower()
                if any(word in lowered for word in ("denied", "permission", "not allowed", "requires approval")):
                    metadata["permission_warning"] = _diagnostic(raw_stderr)
            outcome = "succeeded"
            return ProcessResult(text, proc.returncode, time.monotonic() - started, metadata)
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    except ProviderError:
        raise
    except OSError as exc:
        raise ProviderError(f"Agent {agent.name!r} could not run: {_diagnostic(exc)}") from exc
    finally:
        if proc is not None:
            # A successful CLI can still leave children running with redirected
            # output. End this invocation's group before capturing workspace
            # results, not just when the parent failed or was cancelled.
            await asyncio.shield(_stop_process(proc))
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            record.update({
                "state": "exited" if proc.returncode is not None else "unknown",
                "returncode": proc.returncode,
                "outcome": outcome,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            })
            try:
                _process_record(process_path, record)
            except OSError as exc:
                if outcome == "succeeded":
                    raise ProviderError("Could not persist the finished process checkpoint") from exc


async def _probe(argv: list[str]) -> tuple[int, str]:
    """Bounded help/version invocation, never a model request."""
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        **_spawn_options(),
    )
    assert proc.stdout is not None and proc.stderr is not None
    tasks = [
        asyncio.create_task(_drain(proc.stdout, None, 100_000, "help stdout")),
        asyncio.create_task(_drain(proc.stderr, None, 100_000, "help stderr")),
        asyncio.create_task(proc.wait()),
    ]
    completed = False
    try:
        result = await asyncio.wait_for(asyncio.gather(*tasks), timeout=8)
        completed = True
        return int(result[2]), (result[0] + result[1]).decode("utf-8", errors="replace")
    finally:
        if not completed or proc.returncode is None:
            await asyncio.shield(_stop_process(proc))
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def doctor_agent(agent: AgentSpec) -> dict:
    """Check executable/help capabilities, without reading or exercising auth."""
    prefix = _prefix(agent)
    executable = shutil.which(prefix[0])
    report: dict = {
        "name": agent.name, "provider": agent.provider,
        "executable": executable or prefix[0], "available": executable is not None,
        "ready": False, "version": None, "capabilities": [], "problems": [], "notes": [],
    }
    if executable is None:
        report["problems"].append(f"Executable {prefix[0]!r} is not on PATH")
        return report
    if agent.provider == "command":
        report["ready"] = True
        report["notes"].append("Custom command existence checked; it was not executed. Authentication and behavior are unverified.")
        return report
    try:
        help_argv = prefix + (["exec", "--help"] if agent.provider == "codex" else ["--help"])
        results = await asyncio.gather(
            _probe(prefix + ["--version"]), _probe(help_argv), return_exceptions=True
        )
        version_result, help_result = results
        if isinstance(version_result, BaseException):
            report["notes"].append("Version probe failed or exceeded its limit")
        elif version_result[0] == 0:
            report["version"] = _diagnostic(version_result[1], 200)
        else:
            report["notes"].append("CLI did not return a successful --version response")
        if isinstance(help_result, BaseException):
            report["problems"].append("Help probe failed or exceeded its limit")
            return report
        if help_result[0] != 0:
            report["problems"].append("CLI did not return a successful --help response")
            return report
        help_text = help_result[1]
        expected = _REQUIRED_FLAGS[agent.provider]
        report["capabilities"] = [flag for flag in expected if flag in help_text]
        missing = [flag for flag in expected if flag not in help_text]
        if missing:
            report["problems"].append("Required flags unavailable; update CLI: " + ", ".join(missing))
        report["ready"] = not missing
    except OSError as exc:
        report["problems"].append(_diagnostic(exc))
    report["notes"].append("No login, credential inspection, or live model call was performed; account access remains unverified.")
    if agent.provider == "gemini":
        report["notes"].append("Since 2026-06-18, consumer free/Google AI Pro/Ultra accounts use Antigravity CLI; Gemini CLI remains for supported enterprise/API setups.")
    if agent.provider == "antigravity":
        report["notes"].append("Experimental adapter: plan mode is advisory, and permission denials can still exit 0.")
    return report
