"""Benchmark helpers: t-table, summaries, latency, input cache, a tiny bench and profile."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from yuguard.adapters.bench import (
    BenchConfig,
    ensure_input,
    latency,
    run_bench,
    run_profile,
    spread,
    t_critical_95,
    write_bench,
)
from yuguard.adapters.sysinfo import peak_rss_bytes


def _t_cdf_upper_half(t: float, df: int, steps: int = 20_000) -> float:
    """P(0 <= T <= t) for Student's t by Simpson's rule (independent check of the table)."""
    norm = math.gamma((df + 1) / 2) / (math.sqrt(df * math.pi) * math.gamma(df / 2))
    xs = np.linspace(0.0, t, steps + 1)
    ys = norm * (1 + xs**2 / df) ** (-(df + 1) / 2)
    h = t / steps
    return float(h / 3 * (ys[0] + ys[-1] + 4 * ys[1:-1:2].sum() + 2 * ys[2:-1:2].sum()))


@pytest.mark.parametrize("df", range(1, 31))
def test_t_table_matches_the_t_distribution(df: int) -> None:
    assert _t_cdf_upper_half(t_critical_95(df), df) == pytest.approx(0.475, abs=2e-4)


def test_t_table_bounds() -> None:
    assert t_critical_95(1000) == 1.96
    with pytest.raises(ValueError, match="df"):
        t_critical_95(0)


def test_spread() -> None:
    one = spread([5.0])
    assert (one.n, one.mean, one.ci95) == (1, 5.0, None)
    many = spread([10.0, 12.0, 14.0])
    assert many.mean == 12.0
    assert many.ci95 is not None
    half = t_critical_95(2) * 2.0 / math.sqrt(3)
    assert many.ci95 == (round(12 - half, 3), round(12 + half, 3))
    assert (many.min, many.max) == (10.0, 14.0)


def test_latency_percentiles() -> None:
    ns = np.arange(1, 1001, dtype=np.int64) * 1000  # 1..1000 us
    lat = latency(ns)
    assert lat.count == 1000
    assert lat.p50_us == pytest.approx(500.5)
    assert lat.p99_us == pytest.approx(990.01)
    assert lat.max_us == 1000.0
    assert latency(np.zeros(0, dtype=np.int64)).count == 0


def test_peak_rss_is_readable() -> None:
    rss = peak_rss_bytes()
    assert rss is not None
    assert rss > 1 << 20


def test_input_cache_and_tiny_bench(tmp_path: Path) -> None:
    path, sim, took = ensure_input(tmp_path, "dev", 3, 30)
    assert took is not None
    assert ensure_input(tmp_path, "dev", 3, 30) == (path, sim, None)
    config = BenchConfig(label="test", pack="dev", seed=3, calls=30, workers=1, repeats=2)
    report = run_bench(config, tmp_path, tmp_path / "work")
    assert len(report.repeats) == 2
    assert report.frames > 0
    assert report.calls_per_s.mean > 0
    assert report.agent_turn_latency_p50_us.mean > 0
    assert sum(report.read_engine_write_share) == pytest.approx(1.0, abs=1e-3)
    assert not (tmp_path / "work").exists()
    out = write_bench(report, tmp_path / "bench")
    assert out.name.startswith("test-")
    assert out.read_bytes().startswith(b"{")


def test_profile_text(tmp_path: Path) -> None:
    text = run_profile("dev", 3, 20, cache_dir=tmp_path, work_dir=tmp_path / "w")
    assert "by tottime" in text
    assert "by cumulative" in text
    assert "run_shard" in text
