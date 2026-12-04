"""End-to-end smoke test of the CLI entry point."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from yuguard import __version__
from yuguard.adapters.cli import main

SRC_DIR = Path(__file__).resolve().parents[2] / "src"


def test_run_writes_manifest(tmp_path: Path) -> None:
    assert main(["run", "--out", str(tmp_path)]) == 0
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["yuguard_version"] == __version__
    assert len(manifest["lock_sha256"]) == 64
    assert manifest["cpu_count"] >= 1


def test_module_entry_point_runs(tmp_path: Path) -> None:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "yuguard", "run", "--out", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env={"PYTHONPATH": str(SRC_DIR), "SYSTEMROOT": _systemroot()},
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "YuGuard run manifest" in result.stdout
    assert (tmp_path / "manifest.json").is_file()


def _systemroot() -> str:
    # Windows needs SYSTEMROOT for Python to start; harmless elsewhere.
    return os.environ.get("SYSTEMROOT", "")
