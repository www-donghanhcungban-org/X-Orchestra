"""Strict, data-only contracts. A model may select capabilities, never define them."""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any


class ValidationError(ValueError):
    """Invalid configuration or plan; no child process should be started."""


IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
PROVIDERS = {"claude", "codex", "gemini", "antigravity", "command"}


def identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValidationError(f"{label} must match [a-z][a-z0-9_-]{{0,47}}")
    return value


def text_value(value: Any, label: str, limit: int = 40_000) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValidationError(f"{label} must be nonempty text of at most {limit} characters")
    return value


def integer(value: Any, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValidationError(f"{label} must be an integer from {low} to {high}")
    return value


def string_list(value: Any, label: str, limit: int = 100) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or len(value) > limit:
        raise ValidationError(f"{label} must be a list of at most {limit} strings")
    if any(not isinstance(v, str) or not v or "\0" in v for v in value):
        raise ValidationError(f"{label} contains an invalid string")
    return tuple(value)


def only_keys(value: Any, allowed: set[str], label: str) -> dict:
    if not isinstance(value, dict):
        raise ValidationError(f"{label} must be a JSON object")
    unexpected = set(value) - allowed
    if unexpected:
        raise ValidationError(f"Unknown {label} keys: {', '.join(sorted(unexpected))}")
    return value


def safe_scope(value: str) -> str:
    if value == ".":
        return value
    if "\\" in value or any(c in value for c in "*?[]\0\n\r"):
        raise ValidationError(f"Invalid path scope: {value!r}; use literal files or directory/")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(p in {"..", ".git"} for p in path.parts):
        raise ValidationError(f"Path scope must stay inside the repository: {value!r}")
    normalized = path.as_posix() + ("/" if value.endswith("/") else "")
    if normalized != value or ":" in value:
        raise ValidationError(f"Path scope is not normalized: {value!r}")
    return value


@dataclass(frozen=True)
class AgentSpec:
    name: str
    provider: str
    model: str | None = None
    command: tuple[str, ...] = ()
    max_parallel: int = 1
    timeout: float = 600.0
    description: str = ""

    def __post_init__(self) -> None:
        identifier(self.name, "Agent name")
        if self.provider not in PROVIDERS:
            raise ValidationError(f"Unknown provider {self.provider!r}")
        if self.model is not None:
            text_value(self.model, "Model", 200)
            if self.model.startswith("-"):
                raise ValidationError("Model must not start with '-'")
        object.__setattr__(self, "command", string_list(self.command, "Agent command"))
        if self.provider == "command" and not self.command:
            raise ValidationError("The command provider requires an explicit argv array")
        if self.provider != "command" and self.command:
            raise ValidationError("Only the command provider accepts command argv")
        integer(self.max_parallel, "Agent max_parallel", 1, 32)
        if isinstance(self.timeout, bool) or not isinstance(self.timeout, (float, int)) or not math.isfinite(self.timeout) or not 0.1 <= self.timeout <= 86400:
            raise ValidationError("Agent timeout must be between 0.1 and 86400 seconds")
        if not isinstance(self.description, str) or len(self.description) > 2000:
            raise ValidationError("Agent description must be text of at most 2000 characters")


@dataclass(frozen=True)
class TaskSpec:
    id: str
    title: str
    prompt: str
    agent: str
    depends_on: tuple[str, ...] = ()
    access: str = "read"
    paths: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()
    max_attempts: int = 1

    def __post_init__(self) -> None:
        identifier(self.id, "Task ID")
        identifier(self.agent, "Task agent")
        text_value(self.title, "Task title", 200)
        text_value(self.prompt, "Task prompt")
        if self.access not in {"read", "write"}:
            raise ValidationError("Task access must be read or write")
        for attr in ("depends_on", "paths", "checks"):
            values = string_list(getattr(self, attr), f"Task {attr}")
            if len(set(values)) != len(values):
                raise ValidationError(f"Task {self.id}: duplicate {attr}")
            object.__setattr__(self, attr, values)
        for dep in self.depends_on:
            identifier(dep, "Dependency")
        for check in self.checks:
            identifier(check, "Check")
        for scope in self.paths:
            safe_scope(scope)
        if self.access == "write" and not self.paths:
            raise ValidationError(f"Task {self.id}: write tasks require explicit paths")
        integer(self.max_attempts, "Task max_attempts", 1, 5)

    @classmethod
    def from_dict(cls, data: Any) -> TaskSpec:
        only_keys(data, set(cls.__dataclass_fields__), "task")
        try:
            return cls(**data)
        except TypeError as exc:
            raise ValidationError(f"Invalid task fields: {exc}") from exc


@dataclass(frozen=True)
class Config:
    agents: dict[str, AgentSpec]
    manager: str
    max_parallel: int = 3
    max_output_bytes: int = 2_000_000
    checks: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.agents, dict) or not 1 <= len(self.agents) <= 32:
            raise ValidationError("Configure between 1 and 32 agents")
        for name, agent in self.agents.items():
            if not isinstance(agent, AgentSpec) or agent.name != name:
                raise ValidationError("Agent map key must match AgentSpec.name")
        if self.manager not in self.agents:
            raise ValidationError("Manager must name a configured agent")
        integer(self.max_parallel, "max_parallel", 1, 32)
        integer(self.max_output_bytes, "max_output_bytes", 1024, 50_000_000)
        if not isinstance(self.checks, dict) or len(self.checks) > 50:
            raise ValidationError("checks must map at most 50 names to trusted argv arrays")
        for name, argv in self.checks.items():
            identifier(name, "Check name")
            checked = string_list(argv, "Check argv")
            if not checked:
                raise ValidationError("Check argv cannot be empty")
            self.checks[name] = checked

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "manager": self.manager,
            "max_parallel": self.max_parallel,
            "max_output_bytes": self.max_output_bytes,
            "agents": {name: {key: value for key, value in asdict(agent).items() if key != "name"}
                       for name, agent in self.agents.items()},
            "checks": self.checks,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Config:
        only_keys(data, {"version", "agents", "manager", "max_parallel", "max_output_bytes", "checks"}, "config")
        if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
            raise ValidationError("Only config version 1 is supported")
        raw_agents = data.get("agents")
        if not isinstance(raw_agents, dict):
            raise ValidationError("Config agents must be an object")
        agents = {}
        for name, raw in raw_agents.items():
            only_keys(raw, set(AgentSpec.__dataclass_fields__) - {"name"}, f"agent {name}")
            try:
                agents[name] = AgentSpec(name=name, **raw)
            except TypeError as exc:
                raise ValidationError(f"Invalid agent {name}: {exc}") from exc
        try:
            return cls(agents=agents, **{k: v for k, v in data.items() if k not in {"version", "agents"}})
        except TypeError as exc:
            raise ValidationError(f"Invalid config fields: {exc}") from exc


@dataclass(frozen=True)
class Plan:
    goal: str
    tasks: tuple[TaskSpec, ...]
    version: int = 1

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version != 1:
            raise ValidationError("Only plan version 1 is supported")
        text_value(self.goal, "Goal")
        if not isinstance(self.tasks, (list, tuple)) or not 1 <= len(self.tasks) <= 50 or any(not isinstance(t, TaskSpec) for t in self.tasks):
            raise ValidationError("Plan must have 1 to 50 tasks")
        object.__setattr__(self, "tasks", tuple(self.tasks))
        ids = {t.id for t in self.tasks}
        if len(ids) != len(self.tasks):
            raise ValidationError("Task IDs must be unique")
        for task in self.tasks:
            unknown = set(task.depends_on) - ids
            if unknown:
                raise ValidationError(f"Task {task.id}: unknown dependencies {sorted(unknown)}")
        self.ordered()

    def ordered(self) -> tuple[TaskSpec, ...]:
        ordered = []
        done: set[str] = set()
        while len(done) < len(self.tasks):
            ready = [t for t in self.tasks if t.id not in done and set(t.depends_on) <= done]
            if not ready:
                raise ValidationError("Plan dependencies contain a cycle")
            ordered.extend(ready)
            done.update(t.id for t in ready)
        return tuple(ordered)

    def ancestors(self, task_id: str) -> tuple[TaskSpec, ...]:
        lookup = {t.id: t for t in self.tasks}
        found: set[str] = set()
        def visit(name: str) -> None:
            for dep in lookup[name].depends_on:
                if dep not in found:
                    found.add(dep)
                    visit(dep)
        visit(task_id)
        return tuple(t for t in self.ordered() if t.id in found)

    def validate(self, config: Config) -> None:
        for task in self.tasks:
            if task.agent not in config.agents:
                raise ValidationError(f"Task {task.id}: unknown agent {task.agent}")
            unknown = set(task.checks) - set(config.checks)
            if unknown:
                raise ValidationError(f"Task {task.id}: unknown checks {sorted(unknown)}")
        writers = [t for t in self.tasks if t.access == "write"]
        for i, left in enumerate(writers):
            for right in writers[i + 1:]:
                if left.id in {t.id for t in self.ancestors(right.id)} or right.id in {t.id for t in self.ancestors(left.id)}:
                    continue
                overlap = any(a == "." or b == "." or a == b or (a.endswith("/") and b.startswith(a)) or (b.endswith("/") and a.startswith(b)) for a in left.paths for b in right.paths)
                if overlap:
                    raise ValidationError(f"Independent write tasks {left.id} and {right.id} have overlapping scopes; narrow paths or add a dependency")

    def to_dict(self) -> dict:
        return {"version": self.version, "goal": self.goal, "tasks": [asdict(t) for t in self.tasks]}

    @classmethod
    def from_dict(cls, data: Any) -> Plan:
        only_keys(data, {"version", "goal", "tasks"}, "plan")
        raw = data.get("tasks")
        if not isinstance(raw, list):
            raise ValidationError("Plan tasks must be an array")
        try:
            return cls(goal=data["goal"], tasks=tuple(TaskSpec.from_dict(t) for t in raw), version=data.get("version", 1))
        except KeyError as exc:
            raise ValidationError("Plan requires a goal") from exc


def parse_json(value: str) -> Any:
    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict:
        obj = {}
        for key, item in pairs:
            if key in obj:
                raise ValidationError(f"Duplicate JSON key: {key}")
            obj[key] = item
        return obj
    def bad_constant(value: str) -> None:
        raise ValidationError(f"Nonfinite JSON number: {value}")
    try:
        return json.loads(value, object_pairs_hook=unique_pairs, parse_constant=bad_constant)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON: {exc}") from exc


def load_json(path: Path) -> Any:
    if path.stat().st_size > 1_000_000:
        raise ValidationError("Configuration/plan exceeds 1 MB")
    try:
        return parse_json(path.read_text(encoding="utf-8"))
    except UnicodeError as exc:
        raise ValidationError(f"JSON file must use UTF-8 encoding: {path}") from exc


def plan_from_response(response: str) -> Plan:
    value = response.strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if len(lines) < 3 or lines[0] not in {"```json", "```"} or lines[-1] != "```":
            raise ValidationError("Manager response must contain exactly one JSON object")
        value = "\n".join(lines[1:-1])
    return Plan.from_dict(parse_json(value))
