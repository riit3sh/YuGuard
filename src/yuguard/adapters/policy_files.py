"""Reads policy files from disk (core parses text only)."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from yuguard.adapters.manifest import find_project_root
from yuguard.core.policy import Policy, parse_policy

# v1.yaml stays as it was frozen before the held-out pack was first scored (docs/EVAL.md);
# v2.yaml is v1 plus the changes listed at its top; v3.yaml is v2 plus a broader lexicon (change 4);
# v4.yaml is v3 with the lexicon checked line by line against dev and held-out (change 5).
DEFAULT_POLICY: Final = "v4.yaml"


def default_policy_path() -> Path:
    root = find_project_root()
    if root is None:  # pragma: no cover - only outside a checkout or image
        msg = "cannot locate the project root (uv.lock + pyproject.toml) to find policies/"
        raise FileNotFoundError(msg)
    return root / "policies" / DEFAULT_POLICY


def load_policy(path: Path | None = None) -> Policy:
    return parse_policy((path or default_policy_path()).read_text(encoding="utf-8"))
