# Security and execution boundaries

X-Orchestra 0.1 is a local coordinator for trusted repositories and installed CLI programs. It is not a multi-tenant service or a security sandbox.

## Enforced by this package

- A plan is strict JSON. It can select configured agents and named checks but cannot define commands, environment variables, arbitrary dependencies, or absolute file scopes.
- Commands are argv arrays sent to subprocess APIs, never interpolated into a shell by this package. A trusted configuration can explicitly choose an interpreter or shell; that remains executable local code.
- Each task attempt has a detached Git worktree. Every transitive dependency contributes its own patch once before the worker runs. A later policy check rejects Git-visible edits outside assigned paths, read-task edits, escaping symlinks and known sensitive filenames.
- Git calls made by the coordinator disable hooks, signing, fsmonitor and automatic submodule recursion. This does not disable a provider's own tools or project integrations.
- Logs, timeouts, attempts, task counts and per-run/per-agent concurrency are bounded. Standard POSIX child process groups are terminated on completion/cancellation. Processes that intentionally detach or start remote jobs are outside this mechanism.
- A run lock prevents concurrent coordinators on the same run. Known live interrupted process groups block restart. Stored patches are verified by SHA-256 before reuse. Files and SQLite state are intended for one trusted OS user; hashes do not defend against that same user rewriting both database and patches.

## Not enforced

- Worktrees share the Git object store/config, OS user, credential access and network. A worker may operate outside its cwd if its own runtime permits it. Post-execution path checks do not prevent those side effects.
- Generic commands and Antigravity planning do not provide a hard read-only guarantee. Provider flags differ in enforcement and may change. See [provider contracts](docs/PROVIDERS.md).
- An untrusted repository can contain malicious hooks, instructions, build tooling, tests, dependencies, filters or submodule settings. A test command executes project code. Review/trust repositories and configuration, or use an externally managed container/VM with restricted credentials and network.
- `succeeded` means the configured process/check/path contract passed, not that the implementation is correct. Review text has no universal pass/fail semantics. Configure actual checks and inspect the integration diff.
- Resume is not exactly-once execution for external services. A CLI may have already sent a request before a crash. Retry only idempotent tasks or reconcile side effects first. The process journal has a small spawn-before-write crash window; this version is not a supervisor daemon with OS job ownership.
- No aggregate dollar/token spending limit is enforced. Provider logs may expose usage, but quotas/charges remain provider controlled. `max_parallel` does not coordinate independent runs or account aliases.
- No automatic credential vault, general secret scanner, retention policy, dependency installer, merge, push or deployment is included.

## Data

Native CLIs manage their own credentials. X-Orchestra inherits the process environment so existing CLI authentication can work; it does not read credential files or make provider HTTP requests. Logs and prompts can include source code and other project content. Do not commit run state or upload logs without reviewing them. Common credential-shaped diagnostics are redacted for console errors, but raw local provider logs are retained for debugging.

The default state directory is outside the project. Keep access restricted to your OS account. Run on Linux/WSL for the validated process-group behavior; native Windows/macOS are not certified by the initial local validation.

## Reporting an issue

For a non-sensitive bug, open a repository issue with a minimal sanitized reproduction. Do not include API keys, account sessions, private source or raw logs. Security reports requiring private details should first request a private channel without posting those details publicly.
