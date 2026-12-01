from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from xorchestra.engine import make_plan, resume_run, start_run
from xorchestra.models import AgentSpec, Config, Plan, TaskSpec, ValidationError
from xorchestra.store import Store, run_lock
from xorchestra.workspace import WorkspaceError, WorkspaceManager, inspect_repo


FIXTURE_WORKER = r'''
import json, os, pathlib, sys, time
events = pathlib.Path(sys.argv[1])
control = pathlib.Path(sys.argv[2])
agent = sys.argv[3]
request = json.loads(sys.stdin.read())
phase = request["phase"]
task = request.get("task", {})
task_id = task.get("id", phase)
def event(kind):
    record = {"kind": kind, "phase": phase, "task": task_id, "agent": agent, "time": time.monotonic(), "pid": os.getpid()}
    fd = os.open(events, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(record) + "\n").encode())
    finally:
        os.close(fd)
event("start")
try:
    if phase == "plan":
        if (control / "mutate-planner").exists():
            pathlib.Path("planner-wrote.txt").write_text("unexpected")
        print((control / "plan.json").read_text())
    elif phase == "summary":
        print("summary: " + ", ".join(t["id"] + "=" + t["status"] for t in request["tasks"]))
    else:
        action = json.loads(task["prompt"])
        time.sleep(action.get("sleep", 0))
        if action.get("fail_if") and (control / action["fail_if"]).exists():
            print("Controlled fixture failure", file=sys.stderr)
            sys.exit(7)
        for required in action.get("required_files", []):
            if not pathlib.Path(required).exists():
                print("Missing prerequisite file: " + required, file=sys.stderr)
                sys.exit(8)
        if action.get("write"):
            path = pathlib.Path(action["write"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(action.get("content", "created by " + task_id + "\n"))
        print("Completed fixture task " + task_id)
finally:
    event("end")
'''


def git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=Engine Tests", "-c", "user.email=test@example.invalid", *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout.decode().strip()


class EngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="xorchestra-engine-test-")
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        (self.repo / "README.md").write_text("Original project\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "Initial")
        self.base = inspect_repo(self.repo)
        self.run = self.root / "run"
        self.events = self.root / "fixture-events.jsonl"
        self.control = self.root / "control"
        self.control.mkdir()
        self.worker = self.root / "worker.py"
        self.worker.write_text(FIXTURE_WORKER)
        self.config = Config(
            agents={name: self.agent(name, capacity) for name, capacity in (("alpha", 1), ("beta", 2))},
            manager="alpha", max_parallel=3,
        )

    def tearDown(self):
        self.temp.cleanup()

    def agent(self, name, capacity):
        return AgentSpec(name, "command", command=(sys.executable, str(self.worker), str(self.events), str(self.control), name), max_parallel=capacity, timeout=10)

    def task(self, name, agent="alpha", dependencies=(), writes=None, checks=(), attempts=1, **action):
        if writes:
            action["write"] = writes
        return TaskSpec(
            id=name, title=name.title(), prompt=json.dumps(action), agent=agent,
            depends_on=dependencies, access="write" if writes else "read",
            paths=(writes,) if writes else (), checks=checks, max_attempts=attempts,
        )

    def events_for(self, phase="task"):
        if not self.events.exists():
            return []
        return [item for line in self.events.read_text().splitlines() if (item := json.loads(line))["phase"] == phase]

    def assert_original_untouched(self):
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    async def start(self, plan, summarize=False):
        return await start_run(self.repo, self.config, plan, self.run, summarize=summarize, observe=lambda _: None)

    async def resume(self, retry=False, summarize=False):
        return await resume_run(self.run, retry_failed=retry, summarize=summarize, observe=lambda _: None)

    async def test_global_and_per_agent_parallelism_are_bounded(self):
        plan = Plan("Bounded independent tasks", tuple(
            self.task(f"task-{agent}-{i}", agent=agent, sleep=0.35)
            for agent in ("alpha", "beta") for i in range(3)
        ))
        result = await self.start(plan)
        self.assertEqual(result["status"], "completed")
        current = {"alpha": 0, "beta": 0}
        peak = 0
        for event in sorted(self.events_for(), key=lambda e: e["time"]):
            current[event["agent"]] += 1 if event["kind"] == "start" else -1
            self.assertLessEqual(current["alpha"], 1)
            self.assertLessEqual(current["beta"], 2)
            total = sum(current.values())
            self.assertLessEqual(total, 3)
            peak = max(peak, total)
        self.assertEqual(peak, 3, "Independent subprocesses should actually overlap")
        self.assertEqual(sum(current.values()), 0)
        self.assert_original_untouched()

    async def test_failure_blocks_all_descendants_even_in_reverse_plan_order(self):
        (self.control / "fail").touch()
        plan = Plan("Failure propagation", (
            self.task("grandchild", dependencies=("child",)),
            self.task("child", dependencies=("broken",)),
            self.task("broken", fail_if="fail"),
            self.task("independent", agent="beta"),
        ))
        result = await self.start(plan)
        self.assertEqual(result["status"], "failed")
        rows = {row["id"]: row for row in result["tasks"]}
        self.assertEqual({key: row["status"] for key, row in rows.items()}, {
            "grandchild": "blocked", "child": "blocked", "broken": "failed", "independent": "succeeded",
        })
        self.assertEqual(rows["grandchild"]["attempts"], 0)
        self.assertEqual(rows["child"]["attempts"], 0)
        self.assert_original_untouched()

    async def test_resume_skips_successes_and_requires_explicit_failed_retry(self):
        marker = self.control / "fail"
        marker.touch()
        plan = Plan("Retry after external failure is resolved", (
            self.task("good", agent="beta"),
            self.task("broken", fail_if="fail"),
            self.task("downstream", dependencies=("broken",)),
        ))
        first = await self.start(plan)
        self.assertEqual(first["status"], "failed")
        marker.unlink()
        no_retry = await self.resume()
        self.assertEqual(no_retry["status"], "failed")
        retried = await self.resume(retry=True)
        self.assertEqual(retried["status"], "completed")
        rows = {row["id"]: row for row in retried["tasks"]}
        self.assertEqual(rows["good"]["attempts"], 1)
        self.assertEqual(rows["broken"]["attempts"], 2)
        self.assertEqual(rows["downstream"]["attempts"], 1)
        starts = [event["task"] for event in self.events_for() if event["kind"] == "start"]
        self.assertEqual(starts.count("good"), 1)

    async def test_failed_attempt_with_unused_budget_does_not_bypass_retry_opt_in(self):
        plan = Plan("A coordinator stopped between failure and next scheduling turn", (
            self.task("broken", attempts=2),
        ))
        store = Store(self.run)
        try:
            store.initialize(plan, self.config, self.repo, self.base)
            attempt = store.begin_attempt("broken")
            store.finish_attempt("broken", attempt, "failed", error="Previous failure")
            store.put("status", "interrupted")
        finally:
            store.close()
        result = await self.resume()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["tasks"][0]["attempts"], 1)
        self.assertEqual(self.events_for(), [])

    async def test_dependency_code_is_present_and_configured_check_is_recorded(self):
        self.config = Config(self.config.agents, "alpha", checks={
            "combined": (sys.executable, "-c", "from pathlib import Path; assert Path('src/first.txt').exists() and Path('src/second.txt').exists(); print('combined check passed')"),
        })
        plan = Plan("Dependency materialization", (
            self.task("first", writes="src/first.txt"),
            self.task("second", agent="beta", dependencies=("first",), writes="src/second.txt", required_files=["src/first.txt"]),
            self.task("review", dependencies=("second",), required_files=["src/first.txt", "src/second.txt"], checks=("combined",)),
        ))
        result = await self.start(plan)
        self.assertEqual(result["status"], "completed")
        rows = {row["id"]: row for row in result["tasks"]}
        self.assertEqual(rows["second"]["result"]["changed_files"], ["src/second.txt"])
        self.assertEqual(rows["review"]["result"]["checks"][0]["name"], "combined")
        integration = Path(result["integration"]["path"])
        self.assertTrue((integration / "src" / "first.txt").exists())
        self.assertTrue((integration / "src" / "second.txt").exists())
        self.assert_original_untouched()

    async def test_tampered_success_patch_is_rejected_before_resuming_work(self):
        marker = self.control / "fail"
        marker.touch()
        plan = Plan("Patch integrity", (
            self.task("writer", agent="beta", writes="src/result.txt"),
            self.task("broken", fail_if="fail"),
        ))
        result = await self.start(plan)
        writer = next(row for row in result["tasks"] if row["id"] == "writer")
        patch = Path(writer["result"]["patch"])
        with patch.open("ab") as handle:
            handle.write(b"\n# changed after success\n")
        marker.unlink()
        before = len(self.events_for())
        with self.assertRaisesRegex(RuntimeError, "missing or changed"):
            await self.resume(retry=True)
        self.assertEqual(len(self.events_for()), before)
        self.assert_original_untouched()

    async def test_unknown_process_checkpoint_blocks_resume_if_pid_is_live(self):
        plan = Plan("Unknown termination state", (self.task("one"),))
        store = Store(self.run)
        try:
            store.initialize(plan, self.config, self.repo, self.base)
            store.begin_attempt("one")
            store.put("status", "interrupted")
        finally:
            store.close()
        folder = self.run / "tasks" / "one" / "attempt-1"
        folder.mkdir(parents=True)
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            start_new_session=os.name == "posix",
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            (folder / "process.json").write_text(json.dumps({"state": "unknown", "pid": child.pid}))
            with self.assertRaisesRegex(RuntimeError, "live process|termination|unknown"):
                await self.resume()
        finally:
            child.terminate()
            child.wait(timeout=5)
        self.assertEqual(self.events_for(), [])

    async def test_cancelled_task_is_checkpointed_and_resumes_in_new_attempt(self):
        plan = Plan("Recover interrupted work", (self.task("one", sleep=0.4),))
        running = asyncio.create_task(self.start(plan))
        async def wait_for_worker():
            while not any(event["kind"] == "start" for event in self.events_for()):
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait_for_worker(), timeout=5)
        running.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await running
        store = Store(self.run)
        try:
            self.assertEqual(store.get("status"), "interrupted")
            self.assertEqual(store.rows()["one"]["status"], "interrupted")
        finally:
            store.close()
        result = await self.resume()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["tasks"][0]["attempts"], 2)
        self.assertTrue((self.run / "worktrees" / "one-a1").exists())
        self.assertTrue((self.run / "worktrees" / "one-a2").exists())
        self.assert_original_untouched()

    async def test_recovered_run_regenerates_summary_and_clears_current_run_error(self):
        marker = self.control / "fail"
        marker.touch()
        plan = Plan("Fresh report after recovery", (self.task("one", fail_if="fail"),))
        first = await self.start(plan, summarize=True)
        self.assertIn("one=failed", first["summary"]["text"])
        store = Store(self.run)
        try:
            store.put("run_error", "A previous invocation-level error")
        finally:
            store.close()
        marker.unlink()
        result = await self.resume(retry=True, summarize=True)
        self.assertEqual(result["status"], "completed")
        self.assertIn("one=succeeded", result["summary"]["text"])
        self.assertNotIn("one=failed", result["summary"]["text"])
        self.assertNotIn("A previous invocation-level error", (self.run / "report.md").read_text())

    async def test_summary_workspace_failure_preserves_completed_run(self):
        original = WorkspaceManager.create_task

        def create_task(manager, task_id, patches):
            if task_id.startswith("summary-"):
                raise WorkspaceError("Cannot create summary worktree")
            return original(manager, task_id, patches)

        with patch.object(WorkspaceManager, "create_task", create_task):
            result = await self.start(Plan("Summary failure", (self.task("one"),)), summarize=True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["tasks"][0]["status"], "succeeded")
        self.assertEqual(result["summary"]["status"], "failed")
        self.assertIn("Cannot create summary worktree", result["summary"]["error"])
        self.assertIsNone(result["run_error"])

    async def test_existing_integration_is_verified_after_interrupted_finalization(self):
        plan = Plan("Preserve human integration edits", (self.task("writer", writes="src/result.txt"),))
        result = await self.start(plan)
        integration = Path(result["integration"]["path"])
        store = Store(self.run)
        try:
            store.put("status", "interrupted")
        finally:
            store.close()
        (integration / "README.md").write_text("Human review edit\n")
        with self.assertRaisesRegex(WorkspaceError, "changed"):
            await self.resume()
        self.assertEqual((integration / "README.md").read_text(), "Human review edit\n")
        self.assert_original_untouched()

    async def test_planner_output_is_validated_and_planner_writes_rejected(self):
        plan = Plan("Plan a bounded task", (self.task("one"),))
        (self.control / "plan.json").write_text(json.dumps(plan.to_dict()))
        valid = await make_plan(plan.goal, self.repo, self.config, self.root / "planning-one", observe=lambda _: None)
        self.assertEqual(valid, plan)
        (self.control / "mutate-planner").touch()
        with self.assertRaisesRegex(WorkspaceError, "Read-only task"):
            await make_plan(plan.goal, self.repo, self.config, self.root / "planning-two", observe=lambda _: None)
        self.assertFalse((self.repo / "planner-wrote.txt").exists())
        self.assert_original_untouched()

    def test_run_lock_prevents_two_coordinators(self):
        with run_lock(self.run):
            with self.assertRaisesRegex(RuntimeError, "already owns"):
                with run_lock(self.run):
                    self.fail("Second coordinator obtained the same run lock")


if __name__ == "__main__":
    unittest.main()
