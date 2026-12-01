# Provider adapters

**Research snapshot: 1 December 2026.** X-Orchestra starts installed CLI programs through an argument vector and sends task text on standard input. It does not call provider HTTP APIs, collect API keys, copy login files, or implement a separate authentication service. Each CLI uses its own configured account and environment.

The adapter tests use local subprocess fixtures. They verify permission arguments, output parsing, failures, log limits, timeouts and cancellation. They do **not** establish that a particular paid account, model or installed CLI version can complete a live task. Run `xorchestra doctor` on the machine where the real CLIs will run, then try a small task in a trusted repository.

## Compatibility and permission profiles

| Provider value | Executable | Read task | Write task | Status |
| --- | --- | --- | --- | --- |
| `codex` | `codex` | `read-only` sandbox; approvals denied | `workspace-write` sandbox; approvals denied | Built-in adapter; JSONL output |
| `claude` | `claude` | `dontAsk`; read/search tools only | `acceptEdits`; read/search/edit tools only | Requires current flags including `--safe-mode` and `--permission-prompts` |
| `gemini` | `gemini` | `plan` approval mode | `auto_edit` approval mode | Enterprise/legacy compatibility; account qualification below |
| `antigravity` | `agy` | `plan` execution mode | `accept-edits` execution mode | Experimental; plan mode is an instruction prefix, not a filesystem security boundary |
| `command` | Exact trusted configuration argv | Defined by that command | Defined by that command | Generic text interface; X-Orchestra cannot enforce the command's internal tool permissions |

Worktrees keep file edits apart. They do not isolate operating-system access, credentials, network connections, Git administration, hooks or services started by a CLI. Scope checks detect exported file changes after a task; they cannot undo an external side effect. Run trusted projects, and add a container or VM boundary when that is needed.

The adapters never add permission-bypass or YOLO options. A missing required flag is an error requiring a CLI update; X-Orchestra does not retry by weakening permissions. Built-in providers resolve executable names from `PATH`. Only `command` accepts a configured argv array.

## Google account transition

Google announced that, from **18 June 2026**, Gemini CLI no longer serves free individual, Google AI Pro or Google AI Ultra accounts. Those users moved to Antigravity CLI. Gemini Code Assist Standard/Enterprise and supported paid API/Vertex setups remain a separate supported path. A cached Gemini login alone does not establish continued entitlement. See Google's [transition announcement](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/) and the [official implementation-day notice](https://github.com/google-gemini/gemini-cli/discussions/28017).

Choose `antigravity` for a currently entitled individual Google account; retain `gemini` only for a setup that still has Gemini CLI access. There is no universal promise of free calls, unlimited calls, or shared quotas across these tools. X-Orchestra does not change subscription or account settings.

## Codex

Equivalent read invocation, with the complete task arriving on stdin:

```text
codex -a never exec --sandbox read-only --json --color never -C /path/to/worktree -
```

For a write task, the adapter changes only the sandbox value to `workspace-write`. A configured model adds `--model MODEL`. It does not auto-trust a repository, skip the Git repository check, or enable an unsandboxed mode.

The adapter reads JSONL events, keeps the final `agent_message`, requires a completed turn, and rejects failed/error events even if the process exits zero. It preserves reported usage and thread identifiers without inventing a monetary cost. Intermediate commentary and command output are not mistaken for the final answer.

Saved CLI authentication is reused by `codex exec`. The local implementation environment had `codex-cli 0.172.0-alpha.2`; `codex exec --help` and top-level approval argument parsing were inspected, without a model request. This is an observed version, not a required production pin. Official sources: [non-interactive execution](https://developers.openai.com/codex/noninteractive) and [CLI reference](https://developers.openai.com/codex/cli/reference).

## Claude Code

Equivalent read invocation:

```text
claude -p --output-format json --safe-mode --permission-mode dontAsk --permission-prompts none --disallowedTools mcp__* --tools Read,Glob,Grep
```

For write tasks, the mode becomes `acceptEdits` and the tool list becomes `Read,Glob,Grep,Edit,Write`. The adapter deliberately does not expose Bash, PowerShell or agent-spawning tools. Configure verification commands in X-Orchestra's `checks` map when builds or tests are needed. Model selection adds `--model MODEL`.

`--safe-mode` disables ordinary customizations while preserving normal authentication. It also means project `CLAUDE.md`, custom skills and plugins are not automatically included. Put required instructions in the task/context. Managed policy still applies. `--bare` is not interchangeable: Anthropic documents that bare mode does not use subscription/OAuth login. Normal print mode can load project hooks and MCP configuration without an interactive trust dialog, which is why this adapter selects safe mode.

`--permission-prompts none` requires Claude Code 2.1.259 or later; `doctor` checks flag availability rather than assuming a version string is sufficient. The adapter extracts `structured_output` when present, otherwise `result`, and rejects a failed result envelope. It preserves permission-denial metadata for review.

Official sources: [CLI flags](https://code.claude.com/docs/en/cli-reference), [headless execution and authentication differences](https://code.claude.com/docs/en/headless), and [permission modes](https://code.claude.com/docs/en/permissions).

## Gemini CLI: qualified compatibility

Equivalent read invocation, with task text on stdin:

```text
gemini --output-format json --approval-mode plan --prompt "Complete the task supplied on standard input."
```

For write tasks the mode becomes `auto_edit`; a configured model adds `--model MODEL`. The fixed prompt makes execution non-interactive, and Gemini combines it with the stdin input. The adapter extracts the `response` field, preserves `stats`, and rejects an error envelope.

Gemini's policy engine treats approval requests as denials in headless execution. Existing user/admin policy and configuration can still affect available tools. The adapter does not add `--skip-trust`. If Folder Trust is enabled and a worktree has not been trusted, Gemini can exit with an untrusted-workspace error; review and trust the appropriate project through the CLI's own workflow. It also does not disable or migrate existing extensions or MCP servers.

Official sources: [CLI arguments](https://geminicli.com/docs/cli/cli-reference/), [headless output](https://geminicli.com/docs/cli/headless/), [policy engine](https://geminicli.com/docs/reference/policy-engine/), [folder trust](https://geminicli.com/docs/cli/trusted-folders/), and [authentication](https://geminicli.com/docs/get-started/authentication/). Apply the Google transition qualification above even when an older authentication example suggests individual sign-in.

## Antigravity CLI: experimental

The adapter uses a single-turn JSONL stdin session:

```text
agy --input-format stream-json --output-format stream-json --mode plan --print-timeout 600s --disable-slash-commands
```

It sends one input object, then closes stdin:

```json
{"event":"user","message":{"content":"The complete delegated task"}}
```

For a write task, the execution mode becomes `accept-edits`. The timeout follows the agent configuration, rounded up to whole seconds; the outer process deadline remains authoritative. A configured model adds `--model MODEL`. The adapter does not combine streaming input with `-p`, because the official documentation says the prompt flag is ignored in that mode.

It locates `event: result`, requires `result.status: SUCCESS`, extracts `result.response`, and preserves usage and conversation identifiers. Headless runs use cached CLI authentication; missing authentication in a non-TTY run should fail instead of prompting.

Two distinctions matter when reviewing results. First, Antigravity's `plan` mode adds a planning instruction and is **not** a guaranteed read-only boundary. Second, an action denied by headless permissions can still produce a response and exit zero. Stderr notices remain in the task logs; likely permission notices are also included in metadata. A completed response does not prove that edits or tests occurred. The coordinator's scope checks and configured verification commands provide separate evidence.

The adapter pins the execution mode because CLI defaults have changed. It does not claim that passing `--sandbox` always provides isolation: the current documentation says that the flag can have no effect when the platform sandbox is unavailable. Official sources: [headless protocol](https://antigravity.google/docs/cli/headless/), [execution modes](https://antigravity.google/docs/cli/modes/), and [CLI reference](https://antigravity.google/docs/cli/reference/).

## Custom commands, OpenCode and local models

Use `provider: "command"` to connect a trusted program with this contract:

1. Receive the whole prompt as UTF-8 stdin, followed by EOF.
2. Run in the supplied task worktree.
3. Emit the final result as text on stdout, diagnostics on stderr.
4. Exit nonzero on a failed task. Do not hide an error in a JSON envelope that the generic adapter cannot interpret.

Example agent fragment for an already-installed local model:

```json
{
  "provider": "command",
  "command": ["ollama", "run", "YOUR_INSTALLED_MODEL"],
  "timeout": 600,
  "max_parallel": 1
}
```

Plain `ollama run` is a text/model runner, not automatically a coding agent that can inspect or edit the repository. Supply the relevant context explicitly or connect a coding harness configured for a local model. The [Ollama CLI reference](https://docs.ollama.com/cli) documents integrations with other coding CLIs.

OpenCode can be connected through a wrapper that converts its event stream into this generic text/exit-code contract. Its current official documentation describes `opencode run --format json`, but V1 and V2 permission configuration differ. A wrapper must pin its supported version and deliberately configure unattended permissions. See [OpenCode commands](https://opencode.ai/docs/cli/commands/) and [OpenCode permissions](https://opencode.ai/docs/permissions/). There is no native OpenCode parser in this release.

Configuration argv is executable code that the user controls. Do not accept a command array from an AI-generated plan or from an unreviewed repository. A `model` value does not modify custom argv; put the model flag in the explicit command when needed.

## Lifecycle, diagnostics and recovery

Each invocation streams stdout and stderr into separate files as bytes arrive. Each file has its own configured byte cap; exceeding either cap stops the child and fails the invocation. The runner uses a deadline, closes stdin after sending the prompt, and drains both output pipes concurrently. This prevents a full stderr pipe from deadlocking an otherwise quiet process.

On POSIX, subprocesses start in a new process group. Completion, timeout, cancellation and failure send termination and then a kill signal to that group, so ordinary children cannot keep writing after a successful parent exits. Native Windows uses a new process group and `taskkill /T /F`; process-tree behavior there has not been validated by the Linux fixture tests. Programs that intentionally detach into a new session or delegate remote jobs require their own lifecycle handling.

`process.json` next to stdout records the PID, start time, executable name and lifecycle state. It deliberately omits the full argv and prompt. The record is updated atomically on exit, timeout or cancellation. A coordinator killed without cleanup may leave `state: running`; recovery must check the recorded process before scheduling duplicate work and must not kill an arbitrary reused PID.

Raw logs can contain source code, prompts and anything the invoked program prints. They are created owner-readable and should remain outside Git. User-facing failure excerpts redact common credential formats, but this is not a guarantee that arbitrary program output contains no sensitive data.

`doctor` checks executable presence and, for built-in providers, bounded `--help`/`--version` calls. It never performs login or a paid model request. Custom commands are only checked for executable existence, since executing an unknown program with `--version` could itself have side effects. A ready doctor report establishes a CLI interface, not account entitlement or task correctness.
