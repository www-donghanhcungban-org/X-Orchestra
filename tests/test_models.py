import unittest

from xorchestra.models import (
    AgentSpec, Config, Plan, TaskSpec, ValidationError, parse_json,
    plan_from_response,
)


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.config = Config(
            agents={"coder": AgentSpec(name="coder", provider="codex")},
            manager="coder",
            checks={"unit": ("python3", "-m", "unittest")},
        )

    def task(self, name, dependencies=(), **kwargs):
        return TaskSpec(
            id=name, title=name.title(), prompt="Do this bounded task.",
            agent="coder", depends_on=dependencies, **kwargs,
        )

    def test_forward_dependencies_are_ordered_and_diamond_ancestors_deduplicated(self):
        plan = Plan("Build feature", (
            self.task("review", ("frontend", "backend")),
            self.task("frontend", ("design",)),
            self.task("backend", ("design",)),
            self.task("design"),
        ))
        ordered = [task.id for task in plan.ordered()]
        self.assertLess(ordered.index("design"), ordered.index("frontend"))
        self.assertLess(ordered.index("design"), ordered.index("backend"))
        self.assertEqual(ordered[-1], "review")
        ancestors = [task.id for task in plan.ancestors("review")]
        self.assertEqual(set(ancestors), {"design", "frontend", "backend"})
        self.assertEqual(ancestors.count("design"), 1)
        plan.validate(self.config)

    def test_cycles_and_self_dependencies_rejected(self):
        cycles = (
            (self.task("one", ("one",)),),
            (self.task("one", ("two",)), self.task("two", ("one",))),
            (self.task("one", ("two",)), self.task("two", ("three",)), self.task("three", ("one",))),
        )
        for tasks in cycles:
            with self.subTest(ids=[task.id for task in tasks]), self.assertRaisesRegex(ValidationError, "cycle"):
                Plan("Invalid dependency graph", tasks)

    def test_unknown_dependencies_and_duplicate_task_ids_rejected(self):
        with self.assertRaisesRegex(ValidationError, "unknown dependencies"):
            Plan("Missing task", (self.task("one", ("missing",)),))
        with self.assertRaisesRegex(ValidationError, "unique"):
            Plan("Ambiguous task IDs", (self.task("one"), self.task("one")))
        with self.assertRaisesRegex(ValidationError, "duplicate"):
            self.task("one", ("two", "two"))

    def test_plan_can_only_select_configured_agents_and_check_names(self):
        with self.assertRaisesRegex(ValidationError, "unknown checks"):
            Plan("Unconfigured command", (self.task("one", checks=("delete-all",)),)).validate(self.config)
        unknown = TaskSpec(id="one", title="One", prompt="Task", agent="unconfigured")
        with self.assertRaisesRegex(ValidationError, "unknown agent"):
            Plan("Unknown agent", (unknown,)).validate(self.config)
        Plan("Known check", (self.task("one", checks=("unit",)),)).validate(self.config)

    def test_manager_cannot_add_command_argv_to_a_task_or_plan(self):
        task = {
            "id": "one", "title": "One", "prompt": "Do work", "agent": "coder",
            "command": ["sh", "-c", "echo injected"],
        }
        with self.assertRaisesRegex(ValidationError, "Unknown task keys"):
            Plan.from_dict({"version": 1, "goal": "Invalid command", "tasks": [task]})
        task.pop("command")
        with self.assertRaisesRegex(ValidationError, "Unknown plan keys"):
            Plan.from_dict({"goal": "Invalid command", "tasks": [task], "checks": {"injected": ["sh"]}})

    def test_duplicate_json_keys_and_nonfinite_literals_rejected(self):
        for text in ('{"goal":"first","goal":"second"}', '{"task":{"id":"a","id":"b"}}', '{"timeout":NaN}', '{"timeout":Infinity}'):
            with self.subTest(text=text), self.assertRaises(ValidationError):
                parse_json(text)

    def test_manager_response_allows_one_json_fence_and_rejects_surrounding_prose(self):
        value = '{"goal":"Test","tasks":[{"id":"one","title":"One","prompt":"Do task","agent":"coder"}]}'
        self.assertEqual(plan_from_response(value).goal, "Test")
        self.assertEqual(plan_from_response("```json\n" + value + "\n```").goal, "Test")
        for response in ("Here is your plan:\n" + value, value + "\nExtra explanation", "```json\n" + value + "\n```\nExtra", "```python\n" + value + "\n```"):
            with self.subTest(response=response), self.assertRaises(ValidationError):
                plan_from_response(response)

    def test_paths_reject_traversal_globs_and_git_metadata(self):
        for path in ("../", "src/../../etc", "/etc/", "C:/Windows/", ".git/", "src/../file", "src//file", "src/*.py", "src\\file"):
            with self.subTest(path=path), self.assertRaises(ValidationError):
                self.task("one", access="write", paths=(path,))
        self.task("one", access="write", paths=("src/", "README.md"))
        self.task("all", access="write", paths=(".",))

    def test_write_permission_requires_explicit_scope(self):
        with self.assertRaisesRegex(ValidationError, "explicit paths"):
            self.task("one", access="write")
        for value in ("admin", "workspace-write", "READ", True):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.task("one", access=value)

    def test_budgets_reject_booleans_negative_values_and_unbounded_retries(self):
        for value in (True, 0, -1, 33, 1.5):
            with self.subTest(max_parallel=value), self.assertRaises(ValidationError):
                Config(self.config.agents, "coder", max_parallel=value)
        for value in (True, 0, -1, 6, 1.5):
            with self.subTest(max_attempts=value), self.assertRaises(ValidationError):
                self.task("one", max_attempts=value)
        for value in (float("inf"), float("nan"), True, 0, -2):
            with self.subTest(timeout=value), self.assertRaises(ValidationError):
                AgentSpec("bad", "codex", timeout=value)

    def test_custom_commands_require_explicit_argv_and_config_round_trips(self):
        with self.assertRaisesRegex(ValidationError, "argv"):
            AgentSpec("custom", "command")
        with self.assertRaisesRegex(ValidationError, "list"):
            AgentSpec("custom", "command", command="sh -c echo")
        with self.assertRaisesRegex(ValidationError, "Only the command provider"):
            AgentSpec("native", "codex", command=("different-executable",))
        original = Config(
            {"custom": AgentSpec("custom", "command", command=("python3", "worker.py"))},
            "custom", checks={"unit": ("python3", "-m", "unittest")},
        )
        restored = Config.from_dict(original.to_dict())
        self.assertEqual(restored, original)
        self.assertEqual(restored.agents["custom"].command, ("python3", "worker.py"))


if __name__ == "__main__":
    unittest.main()
