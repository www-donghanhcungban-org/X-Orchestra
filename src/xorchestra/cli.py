"""Small command-line interface; every mutating operation has an explicit verb."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import DEFAULT_CONFIG, load_config
from .engine import make_plan, new_run_dir, resume_run, start_run, state_home, write_report
from .models import Config, Plan, ValidationError, load_json
from .providers import ProviderError, doctor_agent
from .store import Store, atomic_json
from .workspace import WorkspaceError


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="xorchestra", description="One coordinator, many AI CLIs. Local state, isolated worktrees, reviewable results.")
    result.add_argument("--version", action="version", version=f"X-Orchestra {__version__}")
    commands = result.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Write a starter configuration without overwriting existing files")
    init.add_argument("--out", type=Path, default=Path("xorchestra.json"))
    doctor = commands.add_parser("doctor", help="Check CLI executables and capabilities; no model call or login")
    doctor.add_argument("--config", type=Path, default=Path("xorchestra.json"))
    doctor.add_argument("--json", action="store_true")
    for command in ("plan", "mission"):
        cmd = commands.add_parser(command, help="Generate a reviewable task plan" if command == "plan" else "Plan and execute a goal in isolated Git worktrees")
        cmd.add_argument("goal")
        cmd.add_argument("--repo", type=Path, default=Path.cwd())
        cmd.add_argument("--config", type=Path, default=Path("xorchestra.json"))
        cmd.add_argument("--state-dir", type=Path)
        if command == "plan":
            cmd.add_argument("--out", type=Path, default=Path("plan.json"))
        else:
            cmd.add_argument("--no-summary", action="store_true", help="Skip the coordinator's final model call")
    run = commands.add_parser("run", help="Execute an existing validated JSON plan")
    run.add_argument("plan", type=Path)
    run.add_argument("--repo", type=Path, default=Path.cwd())
    run.add_argument("--config", type=Path, default=Path("xorchestra.json"))
    run.add_argument("--state-dir", type=Path)
    run.add_argument("--no-summary", action="store_true")
    validate = commands.add_parser("validate", help="Validate a plan and capabilities without starting workers")
    validate.add_argument("plan", type=Path)
    validate.add_argument("--config", type=Path, default=Path("xorchestra.json"))
    resume = commands.add_parser("resume", help="Resume pending/interrupted work, preserving successful tasks")
    resume.add_argument("run_dir", type=Path)
    resume.add_argument("--retry-failed", action="store_true", help="Authorize another bounded set of attempts for failed tasks")
    resume.add_argument("--no-summary", action="store_true")
    for name in ("status", "report"):
        cmd = commands.add_parser(name, help="Read a run's current state" if name == "status" else "Read the run report")
        cmd.add_argument("run_dir", type=Path)
        cmd.add_argument("--json", action="store_true")
    runs = commands.add_parser("runs", help="List recent local runs")
    runs.add_argument("--state-dir", type=Path)
    runs.add_argument("--json", action="store_true")
    demo = commands.add_parser("demo", help="Run an honest offline demonstration using deterministic subprocesses")
    demo.add_argument("--state-dir", type=Path)
    demo.add_argument("--no-summary", action="store_true")
    return result


def show_plan(plan: Plan) -> None:
    print(f"\nGoal: {plan.goal}\n")
    for task in plan.ordered():
        deps = ", ".join(task.depends_on) or "none"
        print(f"  {task.id:<20} {task.agent:<18} {task.access:<5} after: {deps}")


def show_result(data: dict) -> int:
    print(f"\nRun:    {data['run_dir']}")
    print(f"Status: {data['status']}")
    summary = data.get("summary")
    print(f"Summary: {summary['status'] if summary else 'skipped'}")
    print(f"Report: {Path(data['run_dir']) / 'report.md'}")
    if integration := data.get("integration"):
        print(f"Branch: {integration['branch']}")
        print(f"Review: {integration['path']}")
    return 0 if data["status"] == "completed" else 1


async def demo(state_dir: Path | None, summarize: bool = True) -> dict:
    home = (state_dir or state_home()).expanduser().resolve()
    demo_root = new_run_dir(home, "demos")
    repo = demo_root / "project"
    repo.mkdir()
    (repo / "tests").mkdir()
    (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (repo / "README.md").write_text("# X-Orchestra deterministic demo\n\nThis fixture uses no AI provider or credentials.\n", encoding="utf-8")
    (repo / "tests" / "test_product.py").write_text('import unittest\nfrom greeting import greet\nfrom numbers_demo import add\n\nclass ProductTest(unittest.TestCase):\n    def test_greeting(self):\n        self.assertEqual(greet("team"), "Hello, team!")\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n        self.assertEqual(add(-5, 2), -3)\n', encoding="utf-8")
    git = ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgsign=false", "-c", "user.name=X-Orchestra Demo", "-c", "user.email=demo@localhost", "-C", str(repo)]
    for argv in (["init", "-b", "main"], ["add", "."], ["commit", "-m", "Create deterministic demo fixture"]):
        subprocess.run([*git, *argv], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    fixture = str(Path(__file__).with_name("demo_agent.py").resolve())
    agents = {name: {"provider": "command", "command": [sys.executable, fixture], "timeout": 30, "description": "Deterministic demo fixture; not an AI model"} for name in ["demo-manager", "demo-coder-a", "demo-coder-b", "demo-reviewer"]}
    config = Config.from_dict({"version": 1, "manager": "demo-manager", "max_parallel": 2, "agents": agents, "checks": {"unit": [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]}})
    print("DEMO MODE: deterministic local subprocesses. No AI model, network request, or provider charge.\n")
    artifacts = demo_root / "planning"
    plan = await make_plan("Build two independent modules, then verify their combined behavior", repo, config, artifacts)
    show_plan(plan)
    run_dir = new_run_dir(home)
    print(f"\nRun directory: {run_dir}")
    return await start_run(repo, config, plan, run_dir, summarize=summarize)


async def dispatch(args: argparse.Namespace) -> int:
    command = args.command
    if command == "init":
        if args.out.exists():
            raise ValidationError(f"Refusing to overwrite {args.out}")
        atomic_json(args.out, DEFAULT_CONFIG)
        print(f"Created {args.out.resolve()}. Customize agent providers/models, descriptions, and trusted checks.")
        print("Authenticate each native CLI in its own terminal, then run: xorchestra doctor")
        print("Commit the config if it is inside your target repository; runs require a clean committed checkout.")
        return 0
    if command == "doctor":
        config = load_config(args.config)
        results = await asyncio.gather(*(doctor_agent(a) for a in config.agents.values()))
        git_available = shutil.which("git") is not None
        if args.json:
            print(json.dumps({"git_available": git_available, "agents": results}, ensure_ascii=False, indent=2))
        else:
            print(f"Git: {'available' if git_available else 'MISSING'}")
            for result in results:
                print(f"{result['name']:<18} {result['provider']:<13} {'ready' if result.get('ready') else 'check needed'}  {result.get('version') or ''}")
                for problem in result.get("problems", []):
                    print(f"  {problem}")
                for note in result.get("notes", []):
                    print(f"  {note}")
            print("Doctor checks executable/capabilities only. It does not prove login, quota, model availability, or live compatibility.")
        return 0 if git_available and all(r.get("ready") for r in results) else 1
    if command == "validate":
        plan = Plan.from_dict(load_json(args.plan))
        plan.validate(load_config(args.config))
        show_plan(plan)
        print("\nValid: dependency graph, scoped paths, known agents and trusted checks.")
        return 0
    if command in {"plan", "mission", "run"}:
        config = load_config(args.config)
        repo = args.repo.expanduser().resolve()
        if command == "plan" and args.out.exists():
            raise ValidationError(f"Refusing to overwrite {args.out}")
        if command in {"plan", "mission"}:
            plan = await make_plan(args.goal, repo, config, new_run_dir(args.state_dir, "planning"))
        else:
            plan = Plan.from_dict(load_json(args.plan))
            plan.validate(config)
        show_plan(plan)
        if command == "plan":
            atomic_json(args.out, plan.to_dict())
            print(f"\nPlan saved: {args.out.resolve()}")
            print("Review it before run. If saved inside the target repo, commit it or move it outside to keep the checkout clean.")
            return 0
        run_dir = new_run_dir(args.state_dir)
        print(f"\nRun directory: {run_dir}")
        return show_result(await start_run(repo, config, plan, run_dir, summarize=not args.no_summary))
    if command == "resume":
        return show_result(await resume_run(args.run_dir.expanduser().resolve(), args.retry_failed, not args.no_summary))
    if command in {"status", "report"}:
        run_dir = args.run_dir.expanduser().resolve()
        if not (run_dir / "state.sqlite3").is_file():
            raise ValidationError(f"Run does not exist: {run_dir}")
        store = Store(run_dir)
        try:
            data = store.snapshot()
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            elif command == "report":
                path = run_dir / "report.md"
                if path.is_file():
                    print(path.read_text(encoding="utf-8"))
                else:
                    print("Report is written when the run ends; current task states:")
                    for row in data["tasks"]:
                        print(f"{row['id']:<20} {row['status']:<12} attempts={row['attempts']}")
            else:
                print(f"{data['run_id']}  {data['status']}\n{data['goal']}\n")
                for row in data["tasks"]:
                    print(f"{row['id']:<20} {row['status']:<12} attempts={row['attempts']}")
            return 0
        finally:
            store.close()
    if command == "runs":
        root = (args.state_dir or state_home()).expanduser().resolve() / "runs"
        results = []
        for path in sorted(root.glob("*/state.sqlite3"), reverse=True)[:20]:
            store = Store(path.parent)
            try:
                results.append({"run_dir": str(path.parent), "status": store.get("status"), "goal": store.get("plan", {}).get("goal")})
            finally:
                store.close()
        if args.json:
            print(json.dumps(results, ensure_ascii=False, indent=2))
        else:
            for row in results:
                print(f"{row['status']:<12} {row['run_dir']}\n  {row['goal']}")
            if not results:
                print("No local runs yet. Try: xorchestra demo")
        return 0
    if command == "demo":
        return show_result(await demo(args.state_dir, not args.no_summary))
    raise AssertionError(command)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return asyncio.run(dispatch(args))
    except KeyboardInterrupt:
        print("\nInterrupted. Run state and worktrees were retained; use xorchestra resume RUN_DIR.", file=sys.stderr)
        return 130
    except (ValidationError, ProviderError, WorkspaceError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
