"""Provider protocol and process-lifecycle tests; no network or model calls."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from xorchestra.models import AgentSpec
from xorchestra.providers import ProviderError, build_command, doctor_agent, run_agent


class CommandTests(unittest.TestCase):
    def test_read_and_write_permissions_are_explicit(self):
        expected = {
            "codex": ("--sandbox", "read-only", "workspace-write"),
            "claude": ("--permission-mode", "dontAsk", "acceptEdits"),
            "gemini": ("--approval-mode", "plan", "auto_edit"),
            "antigravity": ("--mode", "plan", "accept-edits"),
        }
        prompt = "A private instruction with $(shell syntax) and 'quotes'"
        for provider, (flag, read_value, write_value) in expected.items():
            for access, value in (("read", read_value), ("write", write_value)):
                with self.subTest(provider=provider, access=access):
                    argv, stdin = build_command(
                        AgentSpec("worker", provider, model="example-model"), prompt, Path("/repo"), access
                    )
                    self.assertEqual(argv[argv.index(flag) + 1], value)
                    self.assertEqual(argv[argv.index("--model") + 1], "example-model")
                    self.assertNotIn(prompt, argv)
                    self.assertIn(prompt, stdin)
                    self.assertFalse(any("bypass" in arg or "skip-permissions" in arg or arg == "yolo" for arg in argv))

    def test_codex_global_approval_flag_and_stdin(self):
        argv, stdin = build_command(AgentSpec("worker", "codex"), "task", Path("/repo"), "read")
        self.assertEqual(argv[:4], ["codex", "-a", "never", "exec"])
        self.assertEqual(argv[-1], "-")
        self.assertEqual(stdin, "task")

    def test_claude_keeps_auth_and_excludes_execution_tools(self):
        argv, _ = build_command(AgentSpec("worker", "claude"), "task", Path("/repo"), "write")
        self.assertIn("--safe-mode", argv)
        self.assertNotIn("--bare", argv)
        self.assertEqual(argv[argv.index("--permission-prompts") + 1], "none")
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep,Edit,Write")

    def test_antigravity_stdin_is_one_user_event(self):
        prompt = "line one\nline two: \"hello\""
        argv, stdin = build_command(AgentSpec("worker", "antigravity"), prompt, Path("/repo"), "read")
        self.assertNotIn("-p", argv)
        self.assertEqual(json.loads(stdin), {"event": "user", "message": {"content": prompt}})
        self.assertEqual(len(stdin.splitlines()), 1)

    def test_custom_command_is_exact_argv(self):
        command = (sys.executable, "my script.py", "--flag=value with spaces")
        argv, stdin = build_command(AgentSpec("worker", "command", command=command), "input", Path("/repo"), "read")
        self.assertEqual(argv, list(command))
        self.assertEqual(stdin, "input")

    def test_unknown_access_fails_before_spawn(self):
        with self.assertRaises(ProviderError):
            build_command(AgentSpec("worker", "codex"), "input", Path("/repo"), "admin")


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.stdout = self.root / "logs" / "stdout.log"
        self.stderr = self.root / "logs" / "stderr.log"

    def command(self, code: str, timeout: float = 5) -> AgentSpec:
        return AgentSpec("fixture", "command", command=(sys.executable, "-c", code), timeout=timeout)

    async def run_fixture(self, agent: AgentSpec, prompt: str = "hello", cap: int = 2_000_000):
        return await run_agent(agent, prompt, self.root, "read", self.stdout, self.stderr, cap)

    def checkpoint(self) -> dict:
        return json.loads((self.stdout.parent / "process.json").read_text())

    async def wait_for_output(self, text: str) -> None:
        for _ in range(150):
            if self.stdout.exists() and text in self.stdout.read_text():
                return
            await asyncio.sleep(0.01)
        self.fail(f"Fixture never emitted {text!r}")

    async def provider_output(self, provider: str, output: str, stderr: str = "", code: int = 0):
        body = (
            "import sys; sys.stdin.read(); "
            f"sys.stdout.write({output!r}); sys.stderr.write({stderr!r}); sys.exit({code})"
        )
        with patch("xorchestra.providers.build_command", return_value=([sys.executable, "-c", body], "input")):
            return await self.run_fixture(AgentSpec("fixture", provider, timeout=5))

    async def test_prompt_is_data_and_checkpoint_contains_no_argv(self):
        secret_prompt = "$(touch injected)\n`touch injected`\nhello"
        code = "import sys; print(sys.stdin.read(), end='')"
        result = await self.run_fixture(self.command(code), secret_prompt)
        self.assertEqual(result.text, secret_prompt)
        self.assertFalse((self.root / "injected").exists())
        checkpoint = self.checkpoint()
        self.assertEqual(checkpoint["state"], "exited")
        self.assertEqual(checkpoint["outcome"], "succeeded")
        self.assertEqual(checkpoint["returncode"], 0)
        self.assertNotIn(secret_prompt, json.dumps(checkpoint))
        self.assertNotIn(code, json.dumps(checkpoint))
        self.assertNotIn("argv", checkpoint)

    async def test_logs_are_incremental(self):
        task = asyncio.create_task(self.run_fixture(self.command(
            "import time; print('started', flush=True); time.sleep(.25); print('finished')"
        )))
        await self.wait_for_output("started")
        self.assertFalse(task.done())
        self.assertEqual(self.checkpoint()["state"], "running")
        result = await task
        self.assertIn("finished", result.text)

    async def test_stdout_and_stderr_caps_are_independent(self):
        result = await self.run_fixture(self.command(
            "import sys; sys.stdout.write('a'*1000); sys.stderr.write('b'*1000)"
        ), cap=1024)
        self.assertEqual(len(result.text), 1000)
        self.assertEqual(self.stderr.stat().st_size, 1000)

    async def test_output_limit_preserves_only_cap(self):
        for stream in ("stdout", "stderr"):
            with self.subTest(stream=stream):
                with self.assertRaisesRegex(ProviderError, "output limit"):
                    await self.run_fixture(self.command(
                        f"import sys, time; sys.{stream}.write('x'*100000); sys.{stream}.flush(); time.sleep(30)"
                    ), cap=1024)
                self.assertLessEqual(self.stdout.stat().st_size, 1024)
                self.assertLessEqual(self.stderr.stat().st_size, 1024)
                self.assertEqual(self.checkpoint()["outcome"], "output_limit")
                self.assertEqual(self.checkpoint()["state"], "exited")

    async def test_timeout_updates_checkpoint(self):
        with self.assertRaisesRegex(ProviderError, "timeout"):
            await self.run_fixture(self.command("import time; time.sleep(30)", timeout=0.15))
        self.assertEqual(self.checkpoint()["outcome"], "timeout")
        self.assertEqual(self.checkpoint()["state"], "exited")

    @unittest.skipUnless(os.name == "posix", "POSIX process-group lifecycle")
    async def test_timeout_stops_grandchild(self):
        sentinel = self.root / "unexpected-grandchild-result"
        child = f"import time; from pathlib import Path; time.sleep(1); Path({str(sentinel)!r}).write_text('escaped')"
        parent = (
            "import subprocess, sys, time; "
            f"subprocess.Popen([sys.executable, '-c', {child!r}]); "
            "print('spawned', flush=True); time.sleep(30)"
        )
        with self.assertRaisesRegex(ProviderError, "timeout"):
            await self.run_fixture(self.command(parent, timeout=0.25))
        await asyncio.sleep(1.1)
        self.assertFalse(sentinel.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX process-group lifecycle")
    async def test_success_stops_children_with_redirected_output(self):
        sentinel = self.root / "late-write-after-success"
        child = f"import time; from pathlib import Path; time.sleep(.5); Path({str(sentinel)!r}).touch()"
        parent = (
            "import subprocess, sys; "
            f"subprocess.Popen([sys.executable, '-c', {child!r}], "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
            "print('done')"
        )
        result = await self.run_fixture(self.command(parent))
        self.assertEqual(result.text.strip(), "done")
        await asyncio.sleep(0.6)
        self.assertFalse(sentinel.exists())

    async def test_cancel_updates_checkpoint_and_ends_child(self):
        task = asyncio.create_task(self.run_fixture(self.command(
            "import time; print('running', flush=True); time.sleep(30)"
        )))
        await self.wait_for_output("running")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.checkpoint()["outcome"], "cancelled")
        self.assertEqual(self.checkpoint()["state"], "exited")

    async def test_failure_redacts_credential_shaped_diagnostic(self):
        with self.assertRaises(ProviderError) as error:
            await self.run_fixture(self.command(
                "import sys; sys.stderr.write('API failure sk-proj-AbCdEfGh1234567890'); sys.exit(2)"
            ))
        self.assertIn("exited 2", str(error.exception))
        self.assertIn("[redacted]", str(error.exception))
        self.assertNotIn("sk-proj-", str(error.exception))

    async def test_missing_executable(self):
        with self.assertRaisesRegex(ProviderError, "was not found"):
            await self.run_fixture(AgentSpec("fixture", "command", command=("xorchestra-uninstalled-fixture-cli",)))

    async def test_empty_custom_command_output_is_valid_for_checks(self):
        result = await self.run_fixture(self.command("pass"), "")
        self.assertEqual(result.text, "")

    async def test_provider_error_envelopes_fail_even_on_exit_zero(self):
        outputs = {
            "claude": {"type": "result", "is_error": True, "result": "permission denied"},
            "gemini": {"response": "", "error": {"message": "quota exhausted"}},
            "antigravity": {"event": "result", "result": {"status": "WAITING", "response": "waiting"}},
            "codex": {"type": "turn.failed", "error": {"message": "auth required"}},
        }
        for provider, envelope in outputs.items():
            with self.subTest(provider=provider):
                with self.assertRaises(ProviderError):
                    await self.provider_output(provider, json.dumps(envelope) + "\n")
                self.assertEqual(self.checkpoint()["outcome"], "failed")
                self.assertEqual(self.checkpoint()["returncode"], 0)

    async def test_claude_structured_output_and_denial_metadata(self):
        payload = {"tasks": []}
        result = await self.provider_output("claude", json.dumps({
            "type": "result", "subtype": "success", "is_error": False,
            "result": "Here is a plan", "structured_output": payload,
            "permission_denials": [{"tool_name": "Bash"}], "session_id": "test-session",
        }))
        self.assertEqual(json.loads(result.text), payload)
        self.assertEqual(result.metadata["session_id"], "test-session")
        self.assertEqual(result.metadata["permission_denials"][0]["tool_name"], "Bash")

    async def test_codex_uses_final_message_not_progress_or_tools(self):
        events = [
            {"type": "thread.started", "thread_id": "thread-one"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "I will investigate"}},
            {"type": "item.completed", "item": {"type": "command_execution", "text": "not an answer"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": '{"tasks": []}'}},
            {"type": "turn.completed", "usage": {"input_tokens": 200}},
        ]
        result = await self.provider_output("codex", "\n".join(json.dumps(e) for e in events))
        self.assertEqual(json.loads(result.text), {"tasks": []})
        self.assertEqual(result.metadata["usage"]["input_tokens"], 200)

    async def test_incomplete_or_malformed_output_fails(self):
        outputs = (
            ("claude", "not json"),
            ("gemini", "[]"),
            ("codex", '{"type":"turn.started"}'),
            ("antigravity", '{"event":"init"}'),
        )
        for provider, output in outputs:
            with self.subTest(provider=provider):
                with self.assertRaises(ProviderError):
                    await self.provider_output(provider, output)

    async def test_antigravity_soft_denial_remains_visible(self):
        result = await self.provider_output("antigravity", json.dumps({
            "event": "result", "result": {"status": "SUCCESS", "response": "Could not run tests", "usage": {}}
        }), stderr="Permission denied: run_command needs approval")
        self.assertIn("permission_warning", result.metadata)
        self.assertIn("permission_note", result.metadata)

    async def test_unsupported_cli_flag_has_upgrade_hint(self):
        with self.assertRaisesRegex(ProviderError, "never silently removed"):
            await self.provider_output("claude", "", "unknown option '--safe-mode'", code=2)

    async def test_doctor_custom_command_is_never_executed(self):
        sentinel = self.root / "doctor-must-not-run-this"
        agent = self.command(f"from pathlib import Path; Path({str(sentinel)!r}).touch()")
        result = await doctor_agent(agent)
        self.assertTrue(result["available"])
        self.assertTrue(result["ready"])
        self.assertFalse(sentinel.exists())

    async def test_doctor_reports_missing_required_flags(self):
        with patch("xorchestra.providers.shutil.which", return_value="/fake/claude"), patch(
            "xorchestra.providers._probe", new=AsyncMock(side_effect=[
                (0, "Claude Code 1.0"), (0, "--print --output-format --permission-mode --tools --disallowedTools")
            ])
        ):
            report = await doctor_agent(AgentSpec("worker", "claude"))
        self.assertTrue(report["available"])
        self.assertFalse(report["ready"])
        self.assertIn("--safe-mode", report["problems"][0])
        self.assertIn("--permission-prompts", report["problems"][0])


if __name__ == "__main__":
    unittest.main()
