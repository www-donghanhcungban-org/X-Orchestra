"""Exercise the installed-style entry point without contacting any model."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = Path(__file__).resolve().parents[1] / "src"
        self.environment = dict(os.environ)
        self.environment["PYTHONPATH"] = str(self.source)
        self.environment["XORCHESTRA_STATE_DIR"] = str(self.root / "state")

    def cli(self, *arguments: str, cwd: Path | None = None, timeout: float = 20):
        return subprocess.run(
            [sys.executable, "-m", "xorchestra", *map(str, arguments)],
            cwd=cwd or self.root, env=self.environment,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            timeout=timeout,
        )

    def config(self, command: list[str]) -> Path:
        path = self.root / "config.json"
        path.write_text(json.dumps({
            "version": 1,
            "manager": "worker",
            "agents": {"worker": {"provider": "command", "command": command, "timeout": 30}},
        }), encoding="utf-8")
        return path

    def plan(self, **task_overrides) -> Path:
        path = self.root / "plan.json"
        task = {"id": "inspect", "title": "Inspect fixture", "prompt": "Read fixture only", "agent": "worker", **task_overrides}
        path.write_text(json.dumps({"version": 1, "goal": "Fixture goal", "tasks": [task]}), encoding="utf-8")
        return path

    @unittest.skipUnless(shutil.which("git"), "Git is required for integration fixtures")
    def create_repo(self) -> Path:
        repo = self.root / "repo"
        repo.mkdir()
        (repo / "README.md").write_text("# CLI lifecycle fixture\n", encoding="utf-8")
        prefix = ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgsign=false",
                  "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "-C", str(repo)]
        for arguments in (("init", "-b", "main"), ("add", "."), ("commit", "-m", "Fixture")):
            subprocess.run([*prefix, *arguments], check=True, capture_output=True, timeout=10)
        return repo

    def test_help_and_version_do_not_require_configuration(self):
        help_result = self.cli("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("mission", help_result.stdout)
        self.assertIn("demo", help_result.stdout)
        version_result = self.cli("--version")
        self.assertEqual(version_result.returncode, 0, version_result.stderr)
        self.assertRegex(version_result.stdout.strip(), r"^X-Orchestra \d+\.\d+\.\d+")
        self.assertFalse((self.root / "state").exists())

    def test_init_creates_valid_config_and_refuses_overwrite(self):
        path = self.root / "config" / "starter.json"
        first = self.cli("init", "--out", path)
        self.assertEqual(first.returncode, 0, first.stderr)
        original = path.read_bytes()
        self.assertEqual(json.loads(original)["version"], 1)
        second = self.cli("init", "--out", path)
        self.assertEqual(second.returncode, 2)
        self.assertIn("Refusing to overwrite", second.stderr)
        self.assertEqual(path.read_bytes(), original)

    def test_validation_reports_bad_json_and_unknown_agent_without_workers(self):
        marker = self.root / "must-not-execute"
        config = self.config([sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"])
        plan = self.plan(agent="unconfigured")
        result = self.cli("validate", plan, "--config", config)
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown agent", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        config.write_text("{broken json", encoding="utf-8")
        result = self.cli("doctor", "--config", config, "--json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Invalid JSON", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(marker.exists())

    def test_doctor_missing_executable_is_json_and_exits_one(self):
        config = self.config(["xorchestra-command-that-does-not-exist-72915"])
        result = self.cli("doctor", "--config", config, "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["agents"][0]["available"])
        self.assertFalse(data["agents"][0]["ready"])

    @unittest.skipUnless(shutil.which("git"), "Git readiness is part of doctor exit status")
    def test_doctor_existing_custom_command_never_executes_it(self):
        marker = self.root / "doctor-side-effect"
        config = self.config([sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"])
        result = self.cli("doctor", "--config", config, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["agents"][0]["ready"])
        self.assertFalse(marker.exists())

    @unittest.skipUnless(shutil.which("git"), "Git is required for demonstration")
    def test_real_demo_with_and_without_summary_preserves_source_checkout(self):
        for no_summary in (False, True):
            with self.subTest(no_summary=no_summary):
                state = self.root / ("without-summary" if no_summary else "with-summary")
                args = ["demo", "--state-dir", str(state)]
                if no_summary:
                    args.append("--no-summary")
                result = self.cli(*args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("DEMO MODE", result.stdout)
                run_dirs = list((state / "runs").iterdir())
                self.assertEqual(len(run_dirs), 1)
                run_dir = run_dirs[0]
                data = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
                self.assertEqual(data["status"], "completed")
                self.assertEqual({row["status"] for row in data["tasks"]}, {"succeeded"})
                self.assertEqual(len(data["tasks"]), 3)
                self.assertTrue((Path(data["integration"]["path"]) / "greeting.py").is_file())
                self.assertFalse((Path(data["repo"]) / "greeting.py").exists())
                source_status = subprocess.run(["git", "-C", data["repo"], "status", "--porcelain"], capture_output=True, text=True, check=True)
                self.assertEqual(source_status.stdout, "")
                if no_summary:
                    self.assertFalse((run_dir / "summary" / "process.json").exists())
                    self.assertNotEqual((data.get("summary") or {}).get("status"), "succeeded")
                else:
                    self.assertEqual(data["summary"]["status"], "succeeded")
                    self.assertIn("Deterministic", data["summary"]["text"])
                status = self.cli("status", run_dir, "--json")
                self.assertEqual(status.returncode, 0, status.stderr)
                self.assertEqual(json.loads(status.stdout)["status"], "completed")
                report = self.cli("report", run_dir)
                self.assertEqual(report.returncode, 0, report.stderr)
                self.assertIn("Task evidence", report.stdout)
                resumed = self.cli("resume", run_dir, "--no-summary")
                self.assertEqual(resumed.returncode, 0, resumed.stderr)
                status = json.loads(self.cli("status", run_dir, "--json").stdout)
                self.assertEqual([row["attempts"] for row in status["tasks"]], [1, 1, 1])

    @unittest.skipUnless(os.name == "posix" and shutil.which("git"), "POSIX SIGINT and Git integration")
    def test_sigint_retains_interrupted_state_and_stops_worker(self):
        repo = self.create_repo()
        config = self.config([sys.executable, "-c", "import time; print('running', flush=True); time.sleep(30)"])
        plan = self.plan()
        state = self.root / "interrupt-state"
        process = subprocess.Popen(
            [sys.executable, "-m", "xorchestra", "run", str(plan), "--config", str(config),
             "--repo", str(repo), "--state-dir", str(state), "--no-summary"],
            cwd=self.root, env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
        worker_journal = None
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and process.poll() is None:
                candidates = list(state.glob("runs/*/tasks/inspect/attempt-1/process.json"))
                if candidates and json.loads(candidates[0].read_text())["state"] == "running":
                    worker_journal = candidates[0]
                    break
                time.sleep(0.02)
            self.assertIsNotNone(worker_journal, "Worker did not reach its running checkpoint")
            worker_pid = json.loads(worker_journal.read_text())["pid"]
            process.send_signal(signal.SIGINT)
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 130, stdout + stderr)
            self.assertIn("Interrupted", stderr)
            checkpoint = json.loads(worker_journal.read_text())
            self.assertEqual(checkpoint["state"], "exited")
            self.assertEqual(checkpoint["outcome"], "cancelled")
            with self.assertRaises(ProcessLookupError):
                os.kill(worker_pid, 0)
            run_dir = next((state / "runs").iterdir())
            report = json.loads((run_dir / "report.json").read_text())
            self.assertEqual(report["status"], "interrupted")
            self.assertEqual(report["tasks"][0]["status"], "interrupted")
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
