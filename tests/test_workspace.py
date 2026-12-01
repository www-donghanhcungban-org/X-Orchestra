from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from xorchestra.workspace import WorkspaceError, WorkspaceManager, inspect_repo


def git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=Test User", "-c", "user.email=test@example.invalid", *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    )
    return result.stdout.decode().strip()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="xorchestra-workspace-test-")
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        (self.repo / "README.md").write_text("Original project\n")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "base.txt").write_text("base\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "Initial project")
        self.base = inspect_repo(self.repo)
        self.run = self.root / "run"
        self.manager = WorkspaceManager(self.repo, self.run, self.base)

    def tearDown(self):
        self.temporary.cleanup()

    def capture(self, workspace, name="artifacts", paths=("src/",), writes=True):
        return self.manager.capture(workspace, paths, writes, self.run / name)

    def assert_original_untouched(self):
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual((self.repo / "src" / "base.txt").read_text(), "base\n")

    def test_dependency_code_visible_and_own_patch_exported_once(self):
        first = self.manager.create_task("backend-a1", [])
        (first.path / "src" / "backend.py").write_text("VALUE = 41\n")
        first_result = self.capture(first, "backend")
        second = self.manager.create_task("frontend-a1", [first_result.patch])
        self.assertEqual((second.path / "src" / "backend.py").read_text(), "VALUE = 41\n")
        (second.path / "src" / "frontend.py").write_text("from .backend import VALUE\n")
        second_result = self.capture(second, "frontend")
        self.assertEqual(second_result.changed_files, ["src/frontend.py"])
        self.assertNotIn("diff --git a/src/backend.py", second_result.patch.read_text())
        downstream = self.manager.create_task("review-a1", [first_result.patch, second_result.patch])
        self.assertTrue((downstream.path / "src" / "backend.py").exists())
        self.assertTrue((downstream.path / "src" / "frontend.py").exists())
        result = self.capture(downstream, "review", paths=(), writes=False)
        self.assertIsNone(result.patch)
        integrated = self.manager.integrate([first_result.patch, second_result.patch], "xorchestra/demo")
        self.assertTrue((integrated.path / "src" / "frontend.py").exists())
        self.assertTrue((integrated.path / "src" / "backend.py").exists())
        again = self.manager.integrate([first_result.patch, second_result.patch], "xorchestra/demo")
        self.assertEqual(again, integrated)
        self.assert_original_untouched()

    def test_worker_commits_are_captured_against_dependency_baseline(self):
        first = self.manager.create_task("commit-a1", [])
        (first.path / "src" / "committed.txt").write_text("worker committed this\n")
        git(first.path, "add", ".")
        git(first.path, "commit", "-m", "Worker's own commit")
        result = self.capture(first)
        self.assertEqual(result.changed_files, ["src/committed.txt"])
        self.assertIn("worker committed this", result.patch.read_text())
        successor = self.manager.create_task("next-a1", [result.patch])
        self.assertTrue((successor.path / "src" / "committed.txt").exists())
        self.assert_original_untouched()

    def test_binary_new_file_and_deletion_survive_integration(self):
        task = self.manager.create_task("binary-a1", [])
        payload = bytes(range(256)) * 12
        (task.path / "src" / "asset.bin").write_bytes(payload)
        (task.path / "src" / "base.txt").unlink()
        result = self.capture(task)
        self.assertIn(b"GIT binary patch", result.patch.read_bytes())
        integrated = self.manager.integrate([result.patch], "xorchestra/binary")
        self.assertEqual((integrated.path / "src" / "asset.bin").read_bytes(), payload)
        self.assertFalse((integrated.path / "src" / "base.txt").exists())
        self.assert_original_untouched()

    def test_conflicting_dependencies_fail_and_preserve_worktree(self):
        patches = []
        for label, content in (("left", "left\n"), ("right", "right\n")):
            task = self.manager.create_task(label, [])
            (task.path / "src" / "base.txt").write_text(content)
            patches.append(self.capture(task, label).patch)
        with self.assertRaisesRegex(WorkspaceError, "Patch conflict"):
            self.manager.create_task("consumer", patches)
        self.assertTrue((self.run / "worktrees" / "consumer" / ".git").exists())
        self.assertTrue(git(self.run / "worktrees" / "consumer", "ls-files", "--unmerged"))
        self.assert_original_untouched()

    def test_independent_edits_to_same_file_merge_in_dependency_worktree(self):
        lines = [f"line {index}\n" for index in range(30)]
        (self.repo / "src" / "base.txt").write_text("".join(lines))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "Long shared file")
        self.base = inspect_repo(self.repo)
        self.manager = WorkspaceManager(self.repo, self.run, self.base)
        patches = []
        for task_id, line_index in (("first", 2), ("second", 25)):
            task = self.manager.create_task(task_id, [])
            updated = lines.copy()
            updated[line_index] = task_id + " changed this\n"
            (task.path / "src" / "base.txt").write_text("".join(updated))
            patches.append(self.capture(task, task_id).patch)
        task = self.manager.create_task("both", patches)
        text = (task.path / "src" / "base.txt").read_text()
        self.assertIn("first changed this", text)
        self.assertIn("second changed this", text)
        self.assertIsNone(self.capture(task, "both", (), False).patch)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_conflicting_integration_never_changes_original_checkout(self):
        patches = []
        for label in ("a", "b"):
            task = self.manager.create_task(label, [])
            (task.path / "src" / "base.txt").write_text(label + "\n")
            patches.append(self.capture(task, label).patch)
        with self.assertRaisesRegex(WorkspaceError, "Patch conflict"):
            self.manager.integrate(patches, "xorchestra/conflict")
        self.assertTrue((self.run / "integration").exists())
        self.assertFalse((self.run / "integration.json").exists())
        with self.assertRaisesRegex(WorkspaceError, "incomplete"):
            self.manager.integrate(patches, "xorchestra/conflict")
        self.assert_original_untouched()

    def test_read_task_mutations_rejected_even_when_committed(self):
        task = self.manager.create_task("reader", [])
        (task.path / "src" / "base.txt").write_text("unexpected\n")
        git(task.path, "add", ".")
        git(task.path, "commit", "-m", "Unexpected write")
        with self.assertRaisesRegex(WorkspaceError, "Read-only task"):
            self.capture(task, paths=(), writes=False)
        self.assert_original_untouched()

    def test_declared_scope_is_enforced(self):
        task = self.manager.create_task("scope", [])
        (task.path / "README.md").write_text("outside src\n")
        with self.assertRaisesRegex(WorkspaceError, "outside its declared paths"):
            self.capture(task)

    def test_committed_change_hidden_by_unstaged_restore_is_rejected(self):
        for writes in (False, True):
            with self.subTest(writes=writes):
                task = self.manager.create_task(f"hidden-{str(writes).lower()}", [])
                (task.path / "README.md").write_text("outside scope\n")
                git(task.path, "add", "README.md")
                git(task.path, "commit", "-m", "Hidden change")
                (task.path / "README.md").write_text("Original project\n")
                with self.assertRaisesRegex(WorkspaceError, "Read-only task|outside its declared paths"):
                    self.capture(task, paths=("src/",) if writes else (), writes=writes)

    def test_allowed_committed_change_restored_in_worktree_exports_no_patch(self):
        task = self.manager.create_task("restored", [])
        (task.path / "src" / "base.txt").write_text("temporary\n")
        git(task.path, "add", ".")
        git(task.path, "commit", "-m", "Temporary change")
        (task.path / "src" / "base.txt").write_text("base\n")
        result = self.capture(task)
        self.assertIsNone(result.patch)
        self.assertEqual(result.changed_files, [])

    def test_scopes_are_literal_and_cannot_escape(self):
        task = self.manager.create_task("scopes", [])
        for scope in ("../", "/tmp/", "src/*.py", "src/../", ".git/", "src\\file"):
            with self.subTest(scope=scope), self.assertRaises(WorkspaceError):
                self.capture(task, paths=(scope,))

    def test_sensitive_files_rejected_but_env_example_allowed(self):
        for index, name in enumerate((".env", ".env.local", "id_rsa", "credentials.json", "server.key")):
            with self.subTest(name=name):
                task = self.manager.create_task(f"secret-{index}", [])
                (task.path / name).write_text("not an actual secret\n")
                with self.assertRaisesRegex(WorkspaceError, "credential-sensitive"):
                    self.capture(task, paths=(".",))
        task = self.manager.create_task("env-example", [])
        (task.path / ".env.example").write_text("EXAMPLE_ONLY=value\n")
        result = self.capture(task, paths=(".",))
        self.assertEqual(result.changed_files, [".env.example"])

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_escaping_symlink_rejected(self):
        task = self.manager.create_task("link", [])
        (task.path / "src" / "outside").symlink_to(self.root / "outside.txt")
        with self.assertRaisesRegex(WorkspaceError, "escapes|Absolute symlinks"):
            self.capture(task)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_internal_relative_symlink_round_trips(self):
        task = self.manager.create_task("link-inside", [])
        (task.path / "src" / "alias").symlink_to("base.txt")
        result = self.capture(task)
        integrated = self.manager.integrate([result.patch], "xorchestra/symlink")
        self.assertTrue((integrated.path / "src" / "alias").is_symlink())
        self.assertEqual((integrated.path / "src" / "alias").read_text(), "base\n")

    def test_dirty_and_unborn_repositories_are_not_reset(self):
        (self.repo / "new.txt").write_text("uncommitted\n")
        with self.assertRaisesRegex(WorkspaceError, "tracked or untracked"):
            inspect_repo(self.repo)
        self.assertEqual((self.repo / "new.txt").read_text(), "uncommitted\n")
        unborn = self.root / "unborn"
        unborn.mkdir()
        git(unborn, "init", "-b", "main")
        with self.assertRaisesRegex(WorkspaceError, "initial commit"):
            inspect_repo(unborn)

    def test_existing_attempt_is_not_silently_reset(self):
        task = self.manager.create_task("one-attempt", [])
        (task.path / "src" / "draft").write_text("keep evidence")
        with self.assertRaisesRegex(WorkspaceError, "already exists"):
            self.manager.create_task("one-attempt", [])
        self.assertEqual((task.path / "src" / "draft").read_text(), "keep evidence")

    def test_changed_integration_refuses_reset(self):
        integrated = self.manager.integrate([], "xorchestra/changed")
        (integrated.path / "README.md").write_text("human review edit\n")
        with self.assertRaisesRegex(WorkspaceError, "was changed"):
            self.manager.integrate([], "xorchestra/changed")
        self.assertEqual((integrated.path / "README.md").read_text(), "human review edit\n")
        self.assert_original_untouched()

    def test_task_cannot_switch_to_named_branch(self):
        task = self.manager.create_task("branch", [])
        git(task.path, "switch", "-c", "unwanted-worker-branch")
        with self.assertRaisesRegex(WorkspaceError, "named branch"):
            self.capture(task)

    def test_task_cannot_discard_dependency_history(self):
        prerequisite = self.manager.create_task("prerequisite", [])
        (prerequisite.path / "src" / "a.txt").write_text("required\n")
        result = self.capture(prerequisite, "pre")
        task = self.manager.create_task("rewrite", [result.patch])
        git(task.path, "reset", "--hard", self.base)
        with self.assertRaisesRegex(WorkspaceError, "rewrote history"):
            self.capture(task)

    def test_repository_hooks_are_disabled_for_all_manager_operations(self):
        marker = self.root / "hook-ran"
        hooks = self.repo / ".git" / "hooks"
        for name in ("post-checkout", "pre-commit", "prepare-commit-msg", "commit-msg", "post-commit"):
            hook = hooks / name
            hook.write_text("#!/bin/sh\nprintf ran >> " + shlex.quote(str(marker)) + "\n")
            hook.chmod(0o755)
        self.assertEqual(inspect_repo(self.repo), self.base)
        task = self.manager.create_task("hooks", [])
        (task.path / "src" / "safe").write_text("safe\n")
        result = self.capture(task)
        self.manager.create_task("hooks-consumer", [result.patch])
        self.manager.integrate([result.patch], "xorchestra/hooks")
        self.assertFalse(marker.exists(), "A repository lifecycle hook executed")
        self.assert_original_untouched()

    def test_inherited_git_environment_cannot_redirect_capture(self):
        task = self.manager.create_task("environment", [])
        (task.path / "src" / "test.txt").write_text("inside task\n")
        previous = os.environ.get("GIT_INDEX_FILE")
        os.environ["GIT_INDEX_FILE"] = str(self.repo / ".git" / "index")
        try:
            result = self.capture(task)
        finally:
            if previous is None:
                os.environ.pop("GIT_INDEX_FILE", None)
            else:
                os.environ["GIT_INDEX_FILE"] = previous
        self.assertEqual(result.changed_files, ["src/test.txt"])
        self.assert_original_untouched()


if __name__ == "__main__":
    unittest.main()
