"""Configuration is trusted local code: command/check arrays can launch programs."""
from pathlib import Path

from .models import Config, load_json


DEFAULT_CONFIG = {
    "version": 1,
    "manager": "planner",
    "max_parallel": 3,
    "max_output_bytes": 2_000_000,
    "agents": {
        "planner": {"provider": "claude", "description": "Break the goal into scoped tasks; synthesize results", "max_parallel": 1, "timeout": 600},
        "implementer": {"provider": "codex", "description": "Implement code in the assigned file scope", "max_parallel": 2, "timeout": 1200},
        "reviewer": {"provider": "claude", "description": "Review code, risks, and evidence independently", "max_parallel": 1, "timeout": 600},
    },
    "checks": {},
}


def load_config(path: Path) -> Config:
    return Config.from_dict(load_json(path))
