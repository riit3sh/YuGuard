"""Reads policy files from disk (core parses text only)."""

from __future__ import annotations

from pathlib import Path

from yuguard.adapters.manifest import find_project_root
from yuguard.core.policy import Policy, parse_policy


def default_policy_path() -> Path:
    root = find_project_root()
    if root is None:  # pragma: no cover - only outside a checkout or image
        msg = "cannot locate the project root (uv.lock + pyproject.toml) to find policies/"
        raise FileNotFoundError(msg)
    return root / "policies" / "v1.yaml"


def load_policy(path: Path | None = None) -> Policy:
    return parse_policy((path or default_policy_path()).read_text(encoding="utf-8"))
