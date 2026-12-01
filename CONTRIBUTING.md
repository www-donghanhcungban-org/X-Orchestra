# Contributing

Use Python 3.11+ and Git. Runtime code uses the Python standard library.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
xorchestra demo
```

Changes should address a concrete observable behavior. Add focused regression tests for a defect or a new contract; avoid tests that only duplicate implementation details. The test suite must not contact a model provider or need credentials.

Provider changes need current primary documentation, realistic sanitized success/error envelopes, explicit permissions, bounded output, timeout/cancellation behavior, and doctor capability handling. Never silently remove permission flags or add bypass/YOLO flags to get a run to pass.

Scheduler changes must preserve task ownership, transitive dependency visibility, finite retries, successful-task reuse, and reviewable Git integration. Keep original checkout preservation and non-sandbox limitations explicit.

Documentation should separate implemented behavior, locally tested behavior, live-provider verification, and roadmap. Do not claim model quality, cost savings, or production readiness without measurements.

Existing research links are sources for ideas, not permission to copy code under a different license.
