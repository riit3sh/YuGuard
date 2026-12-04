"""Run manifest: records the environment every output was produced in.

Every benchmark or report file carries one, so each number can be traced to a commit,
a lockfile and a machine.
"""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import msgspec

from yuguard import __version__

_REPO_MARKERS = ("uv.lock", "pyproject.toml")


class Manifest(msgspec.Struct, frozen=True, kw_only=True):
    yuguard_version: str
    git_sha: str
    git_dirty: bool | None  # uncommitted changes to tracked files; None outside a git checkout
    lock_sha256: str
    python: str
    implementation: str
    platform: str
    machine: str
    cpu_count: int
    created_utc: str


def find_project_root(start: Path | None = None) -> Path | None:
    """Walk up from ``start`` to the first directory that holds the lockfile and pyproject."""
    here = (start or Path(__file__)).resolve()
    for candidate in (here, *here.parents):
        if all((candidate / marker).is_file() for marker in _REPO_MARKERS):
            return candidate
    return None


def _lock_sha256(root: Path | None) -> str:
    if root is None:
        return "unknown"
    return hashlib.sha256((root / "uv.lock").read_bytes()).hexdigest()


def _git_sha(root: Path | None) -> str:
    env_sha = os.environ.get("YUGUARD_GIT_SHA", "").strip()
    if env_sha and env_sha != "unknown":
        return env_sha
    if root is None or not (root / ".git").exists():
        return "unknown"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - git resolved from PATH on purpose
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return result.stdout.strip() or "unknown"


def _git_dirty(root: Path | None) -> bool | None:
    if root is None or not (root / ".git").exists():
        return None
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],  # noqa: S607 - git from PATH
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return bool(result.stdout.strip())


def build_manifest() -> Manifest:
    root = find_project_root()
    return Manifest(
        yuguard_version=__version__,
        git_sha=_git_sha(root),
        git_dirty=_git_dirty(root),
        lock_sha256=_lock_sha256(root),
        python=platform.python_version(),
        implementation=sys.implementation.name,
        platform=platform.platform(),
        machine=platform.machine(),
        cpu_count=os.cpu_count() or 1,
        created_utc=datetime.now(UTC).isoformat(timespec="seconds"),
    )
