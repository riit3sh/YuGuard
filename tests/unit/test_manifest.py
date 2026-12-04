"""Run manifest: fallbacks must degrade to 'unknown', never crash or invent values."""

from __future__ import annotations

from pathlib import Path

import pytest

from yuguard.adapters import manifest as m


def test_find_project_root_from_repo() -> None:
    root = m.find_project_root()
    assert root is not None
    assert (root / "uv.lock").is_file()


def test_find_project_root_outside_repo(tmp_path: Path) -> None:
    assert m.find_project_root(tmp_path) is None


def test_lock_hash_unknown_without_root() -> None:
    assert m._lock_sha256(None) == "unknown"


def test_git_sha_prefers_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YUGUARD_GIT_SHA", "abc1234")
    assert m._git_sha(None) == "abc1234"


@pytest.mark.parametrize("value", ["", "unknown"])
def test_git_sha_ignores_placeholder_env(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("YUGUARD_GIT_SHA", value)
    assert m._git_sha(None) == "unknown"


def test_git_sha_unknown_without_git_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("YUGUARD_GIT_SHA", raising=False)
    assert m._git_sha(tmp_path) == "unknown"


def test_git_sha_unknown_when_git_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("YUGUARD_GIT_SHA", raising=False)
    (tmp_path / ".git").mkdir()  # a .git that is not a repository: git rev-parse fails
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert m._git_sha(tmp_path) == "unknown"


def test_build_manifest_fields() -> None:
    manifest = m.build_manifest()
    assert manifest.cpu_count >= 1
    assert manifest.python.startswith("3.12")
    assert len(manifest.lock_sha256) == 64


def test_git_dirty_without_a_checkout(tmp_path: Path) -> None:
    assert m._git_dirty(None) is None
    assert m._git_dirty(tmp_path) is None


def test_git_dirty_when_git_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert m._git_dirty(tmp_path) is None


def test_git_dirty_in_this_checkout() -> None:
    assert m._git_dirty(m.find_project_root()) in (True, False)
