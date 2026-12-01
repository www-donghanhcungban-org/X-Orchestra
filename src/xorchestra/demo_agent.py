"""Deterministic subprocess fixture, not an AI model. Used by `xorchestra demo`."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def main() -> int:
    request = json.load(sys.stdin)
    phase = request["phase"]
    if phase == "plan":
        print(json.dumps({"version": 1, "goal": request["goal"], "tasks": [
            {"id": "greeting", "title": "Create greeting module", "agent": "demo-coder-a", "prompt": "Create greeting.py exposing greet(name) with a friendly greeting", "depends_on": [], "access": "write", "paths": ["greeting.py"], "checks": [], "max_attempts": 1},
            {"id": "numbers", "title": "Create arithmetic module", "agent": "demo-coder-b", "prompt": "Create numbers_demo.py exposing add(a,b)", "depends_on": [], "access": "write", "paths": ["numbers_demo.py"], "checks": [], "max_attempts": 1},
            {"id": "review", "title": "Verify both dependency modules", "agent": "demo-reviewer", "prompt": "Confirm both modules exist and behave correctly, then report evidence", "depends_on": ["greeting", "numbers"], "access": "read", "paths": [], "checks": ["unit"], "max_attempts": 1},
        ]}))
    elif phase == "task":
        task = request["task"]["id"]
        # The small pause makes overlap visible in the durable event timestamps.
        time.sleep(0.15)
        if task == "greeting":
            Path("greeting.py").write_text('def greet(name):\n    return f"Hello, {name}!"\n', encoding="utf-8")
            print("DEMO FIXTURE: wrote greeting.py. No model was called.")
        elif task == "numbers":
            Path("numbers_demo.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            print("DEMO FIXTURE: wrote numbers_demo.py. No model was called.")
        elif task == "review":
            sys.path.insert(0, str(Path.cwd()))
            from greeting import greet
            from numbers_demo import add
            assert greet("team") == "Hello, team!"
            assert add(2, 3) == 5
            assert {x["task_id"] for x in request["dependency_results"]} == {"greeting", "numbers"}
            print("DEMO FIXTURE: both upstream modules are visible in this worktree; assertions passed. Named unit check will run separately.")
        else:
            raise ValueError(f"Unknown demo task: {task}")
    elif phase == "summary":
        succeeded = sum(t["status"] == "succeeded" for t in request["tasks"])
        print(f"## Deterministic demonstration\n\n{succeeded}/3 tasks completed. Two independent subprocesses produced modules; the dependent reviewer saw both changes and the configured unit check ran. This demonstrates orchestration, not AI quality or live-provider compatibility.")
    else:
        raise ValueError(f"Unknown demo phase: {phase}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
