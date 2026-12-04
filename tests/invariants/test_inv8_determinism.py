"""I8 Determinism: same input + seed + policy gives byte-identical results, whatever the worker
count (1/2/4), the process's hash seed, or the run.

Compared outputs: the simulated input and labels, ``summaries.jsonl``, ``quarantine.jsonl``,
``audit_heads.json`` (fingerprints every per-call audit chain), ``eval.json`` and ``report.json``.
Not compared: ``manifest.json`` and ``timings.json`` (time of day, durations) and the layout of the
per-shard audit files, which by design depends on the worker count (their chains do not).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from yuguard.adapters.pipeline import PackPlan, run_pipeline

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
CALLS = 150
DETERMINISTIC = (
    "report.json",
    "dev/eval.json",
    "dev/summaries.jsonl",
    "dev/quarantine.jsonl",
    "dev/audit_heads.json",
    "dev/input/frames.jsonl",
    "dev/input/labels.jsonl",
)


def _outputs(out: Path) -> dict[str, bytes]:
    return {name: (out / name).read_bytes() for name in DETERMINISTIC}


def _run(out: Path, seed: int, workers: int) -> dict[str, bytes]:
    run_pipeline(out, [PackPlan("dev", CALLS)], seed=seed, workers=workers, replicates=200)
    return _outputs(out)


@pytest.mark.parametrize("seed", [1, 2])
def test_worker_count_does_not_change_any_output(tmp_path: Path, seed: int) -> None:
    runs = {w: _run(tmp_path / f"w{w}", seed, w) for w in (1, 2, 4)}
    assert runs[1] == runs[2] == runs[4]
    assert runs[1] == _run(tmp_path / "again", seed, 1)  # and a repeat run
    assert all(runs[1][name] for name in DETERMINISTIC if "quarantine" not in name)


def test_seeds_change_the_data(tmp_path: Path) -> None:
    a, b = _run(tmp_path / "a", 1, 1), _run(tmp_path / "b", 2, 1)
    assert a["dev/input/frames.jsonl"] != b["dev/input/frames.jsonl"]
    assert a["dev/summaries.jsonl"] != b["dev/summaries.jsonl"]


def test_hash_seed_does_not_change_any_output(tmp_path: Path) -> None:
    """Built-in ``hash()`` is salted per process; nothing may depend on it (sets, dict order...)."""
    reference = _run(tmp_path / "inproc", 3, 2)
    for hash_seed in ("0", "12345"):
        out = tmp_path / f"h{hash_seed}"
        argv = ["run", "--out", str(out), "--calls", str(CALLS), "--seed", "3", "--packs", "dev"]
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "yuguard", *argv, "--workers", "2", "--replicates", "200"],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PYTHONPATH": str(SRC_DIR), "PYTHONHASHSEED": hash_seed},
            timeout=300,
        )
        assert result.returncode == 0, result.stderr
        assert _outputs(out) == reference
