# Validation record — 0.1.0

Date: **2026-12-01**. This record separates local evidence from unverified provider behavior.

## Local evidence

The complete standard-library test suite passed: **74 tests**, using the local Linux execution environment. The recorded full run completed in approximately 11.6 seconds; this timing is a test-environment observation, not an application performance benchmark.

| Area | Tests | Evidence exercised |
| --- | ---: | --- |
| CLI | 7 | Real entry point, init/no overwrite, doctor JSON/exit codes, demo, status/report, SIGINT and retained state |
| Engine | 12 | Global/per-agent concurrency, dependency visibility, configured checks, retries/resume, blocked descendants, patch tamper, run lock, interrupted finalization |
| Plan/config | 11 | DAG/cycles, references, scopes, strict JSON, no executable injection through plan, finite budgets |
| Providers | 25 | CLI argv, realistic success/error envelopes, incremental logs, stdout/stderr caps, timeout/cancellation, child-process cleanup, safe doctor behavior |
| Git workspaces | 19 | Dependency materialization, own patch export, worker commits, conflicts, binary/deletion/symlink changes, path policy, hook suppression, original-checkout preservation |

Reproduce:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m xorchestra demo
```

The end-to-end demonstration completed with two independent worker subprocesses, one dependent review subprocess, the named unit check, a separate integration branch and final synthesis. The demo explicitly uses deterministic local programs and no model account.

Editable installation and wheel packaging both succeeded. Example JSON files parse and validate against their contracts. Local `doctor` detected Codex `0.172.0-alpha.2` and the required executable flags without a model request.

## Not established by these results

- No live Claude/Codex/Gemini/Antigravity account turn was performed during this implementation.
- Native Windows and macOS operation are not certified by the local Linux test run. Ubuntu/WSL is the initial recommended execution environment; WSL itself was not a separate live test host.
- No measured cost reduction, coding-quality improvement, model ranking or production load benchmark is claimed.
- The test suite does not prove OS sandbox isolation, resistance to every malicious repository, or exactly-once external side effects.
- A configured GitHub Actions matrix is not itself evidence of a passing remote run. Check the repository Actions page for the actual result and commit.

## Acceptance meaning

`succeeded` means the CLI contract completed, selected checks exited zero and Git-visible changes passed the scoped-path contract. It does not mean a human accepted the result. A combined-code check must run in a downstream task whose dependencies include all relevant implementation work. AI-generated summaries are labeled separately from process/check evidence.
