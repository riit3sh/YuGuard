"""Benchmark and profile runs: the only source of performance numbers in the docs.

``run_bench`` audits a simulated input ``repeats`` times with ``measure=True`` and records, per
repeat: wall time, frames/s and calls/s, per-worker CPU, peak memory, the read/engine/write split,
and per-frame and per-agent-turn latency percentiles. Summaries over repeats report the mean and a
95% t-interval (run-to-run variation is the dominant uncertainty; within one run the percentiles
rest on hundreds of thousands of samples). The input is generated once per (pack, seed, calls) and
cached; generation time is reported separately and is not part of throughput.

Latency is the wall time of one ``engine.process`` call. For an agent turn it is measured on the
frame that completes the turn (its eot chunk), which is when the guard decides ALLOW/BLOCK.
"""

from __future__ import annotations

import cProfile
import io
import math
import pstats
import shutil
import statistics
import time
from pathlib import Path
from typing import Final

import msgspec
import numpy as np
import numpy.typing as npt

from yuguard.adapters.manifest import Manifest, build_manifest
from yuguard.adapters.parallel import ShardResult, audit_run_detailed, run_shard
from yuguard.adapters.policy_files import load_policy
from yuguard.adapters.simulate import FRAMES_FILE, SimResult, simulate_to
from yuguard.adapters.train import train_scorer
from yuguard.core.policy import Policy
from yuguard.core.scoring import IntentScorer

_SIM_META: Final = "sim.json"
# Two-sided 95% critical values of Student's t for df = 1..30 (checked numerically in the tests).
_T95: Final = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)  # fmt: skip
_Z95: Final = 1.960
_MIB: Final = 1024 * 1024


def t_critical_95(df: int) -> float:
    if df < 1:
        msg = "df must be >= 1"
        raise ValueError(msg)
    return _T95[df - 1] if df <= len(_T95) else _Z95


class Spread(msgspec.Struct, frozen=True, kw_only=True):
    n: int
    mean: float
    ci95: tuple[float, float] | None  # t-interval over repeats; None for a single repeat
    min: float
    max: float


def spread(values: list[float]) -> Spread:
    mean = statistics.fmean(values)
    ci = None
    if len(values) > 1:
        half = t_critical_95(len(values) - 1) * statistics.stdev(values) / math.sqrt(len(values))
        ci = (round(mean - half, 3), round(mean + half, 3))
    lo, hi = round(min(values), 3), round(max(values), 3)
    return Spread(n=len(values), mean=round(mean, 3), ci95=ci, min=lo, max=hi)


class Latency(msgspec.Struct, frozen=True, kw_only=True):
    count: int
    p50_us: float
    p95_us: float
    p99_us: float
    max_us: float


def latency(ns: npt.NDArray[np.int64]) -> Latency:
    if ns.size == 0:
        return Latency(count=0, p50_us=0.0, p95_us=0.0, p99_us=0.0, max_us=0.0)
    p50, p95, p99 = (float(v) / 1000.0 for v in np.percentile(ns, [50, 95, 99]))
    return Latency(
        count=int(ns.size),
        p50_us=round(p50, 2),
        p95_us=round(p95, 2),
        p99_us=round(p99, 2),
        max_us=round(float(ns.max()) / 1000.0, 2),
    )


class WorkerBench(msgspec.Struct, frozen=True, kw_only=True):
    shard: int
    calls: int
    frames: int
    wall_s: float
    cpu_s: float
    peak_rss_mib: float | None
    read_s: float
    engine_s: float
    write_s: float


class RepeatBench(msgspec.Struct, frozen=True, kw_only=True):
    wall_s: float
    frames_per_s: float
    calls_per_s: float
    cpu_ms_per_call: float  # all workers' CPU time / calls
    frame_latency: Latency
    agent_turn_latency: Latency
    workers: tuple[WorkerBench, ...]


class BenchConfig(msgspec.Struct, frozen=True, kw_only=True):
    label: str
    pack: str
    seed: int
    calls: int
    workers: int
    repeats: int


class BenchReport(msgspec.Struct, frozen=True, kw_only=True):
    config: BenchConfig
    manifest: Manifest
    input: SimResult
    input_bytes: int
    generation_s: float | None  # None when the cached input was reused
    classifier_train_s: float | None = None  # one-time training before the repeats (None: no classifier)
    frames: int
    repeats: tuple[RepeatBench, ...]
    frames_per_s: Spread
    calls_per_s: Spread
    wall_s: Spread
    cpu_ms_per_call: Spread
    frame_latency_p50_us: Spread
    frame_latency_p99_us: Spread
    agent_turn_latency_p50_us: Spread
    agent_turn_latency_p95_us: Spread
    agent_turn_latency_p99_us: Spread
    peak_rss_mib_max: float | None
    read_engine_write_share: tuple[float, float, float]  # of the workers' summed measured time


def ensure_input(cache_dir: Path, pack: str, seed: int, calls: int) -> tuple[Path, SimResult, float | None]:
    """Simulated input for (pack, seed, calls), generated once and reused while its record matches."""
    where = cache_dir / f"{pack}-s{seed}-n{calls}"
    meta = where / _SIM_META
    if meta.is_file() and (where / FRAMES_FILE).is_file():
        cached = msgspec.json.decode(meta.read_bytes(), type=SimResult)
        if (cached.pack, cached.seed, cached.calls) == (pack, seed, calls):
            return where / FRAMES_FILE, cached, None
    t0 = time.perf_counter()
    result = simulate_to(where, pack, seed, calls, load_policy())
    took = time.perf_counter() - t0
    meta.write_bytes(msgspec.json.encode(result))
    return where / FRAMES_FILE, result, round(took, 3)


def _repeat(results: list[ShardResult], wall_s: float, frames: int, calls: int) -> RepeatBench:
    frame_ns: list[npt.NDArray[np.int64]] = []
    agent_ns: list[npt.NDArray[np.int64]] = []
    workers: list[WorkerBench] = []
    for r in results:
        t = r.timing
        assert t is not None  # noqa: S101 - measure=True always sets timing
        frame_ns.append(np.frombuffer(t.frame_ns, dtype=np.int64))
        agent_ns.append(np.frombuffer(t.agent_turn_ns, dtype=np.int64))
        workers.append(
            WorkerBench(
                shard=r.shard,
                calls=r.calls,
                frames=r.frames,
                wall_s=round(t.wall_s, 3),
                cpu_s=round(t.cpu_s, 3),
                peak_rss_mib=None if t.peak_rss_bytes is None else round(t.peak_rss_bytes / _MIB, 1),
                read_s=round(t.read_s, 3),
                engine_s=round(t.engine_s, 3),
                write_s=round(t.write_s, 3),
            )
        )
    cpu = sum(w.cpu_s for w in workers)
    return RepeatBench(
        wall_s=round(wall_s, 3),
        frames_per_s=round(frames / wall_s, 1),
        calls_per_s=round(calls / wall_s, 1),
        cpu_ms_per_call=round(1000 * cpu / calls, 4),
        frame_latency=latency(np.concatenate(frame_ns)),
        agent_turn_latency=latency(np.concatenate(agent_ns)),
        workers=tuple(workers),
    )


def _trained(policy: Policy) -> tuple[IntentScorer | None, float | None]:
    if policy.classifier is None:
        return None, None
    t0 = time.perf_counter()
    scorer = train_scorer(policy)
    return scorer, round(time.perf_counter() - t0, 3)


def run_bench(config: BenchConfig, cache_dir: Path, work_dir: Path) -> BenchReport:
    manifest = build_manifest()
    frames_path, sim, generation_s = ensure_input(cache_dir, config.pack, config.seed, config.calls)
    scorer, train_s = _trained(load_policy())  # once, outside the timed repeats
    repeats: list[RepeatBench] = []
    frames = 0
    for _ in range(config.repeats):
        shutil.rmtree(work_dir, ignore_errors=True)
        t0 = time.perf_counter()
        run, shards = audit_run_detailed(frames_path, work_dir, config.workers, measure=True, scorer=scorer)
        wall = time.perf_counter() - t0
        frames = run.frames
        repeats.append(_repeat(shards, wall, run.frames, run.calls))
    shutil.rmtree(work_dir, ignore_errors=True)
    workers = [w for r in repeats for w in r.workers]
    measured = sum(w.read_s + w.engine_s + w.write_s for w in workers) or 1.0
    rss = [w.peak_rss_mib for w in workers if w.peak_rss_mib is not None]
    return BenchReport(
        config=config,
        manifest=manifest,
        input=sim,
        input_bytes=frames_path.stat().st_size,
        generation_s=generation_s,
        classifier_train_s=train_s,
        frames=frames,
        repeats=tuple(repeats),
        frames_per_s=spread([r.frames_per_s for r in repeats]),
        calls_per_s=spread([r.calls_per_s for r in repeats]),
        wall_s=spread([r.wall_s for r in repeats]),
        cpu_ms_per_call=spread([r.cpu_ms_per_call for r in repeats]),
        frame_latency_p50_us=spread([r.frame_latency.p50_us for r in repeats]),
        frame_latency_p99_us=spread([r.frame_latency.p99_us for r in repeats]),
        agent_turn_latency_p50_us=spread([r.agent_turn_latency.p50_us for r in repeats]),
        agent_turn_latency_p95_us=spread([r.agent_turn_latency.p95_us for r in repeats]),
        agent_turn_latency_p99_us=spread([r.agent_turn_latency.p99_us for r in repeats]),
        peak_rss_mib_max=max(rss) if rss else None,
        read_engine_write_share=(
            round(sum(w.read_s for w in workers) / measured, 4),
            round(sum(w.engine_s for w in workers) / measured, 4),
            round(sum(w.write_s for w in workers) / measured, 4),
        ),
    )


def short_sha(manifest: Manifest) -> str:
    return manifest.git_sha[:12] if manifest.git_sha != "unknown" else "unknown"


def write_bench(report: BenchReport, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{report.config.label}-{short_sha(report.manifest)}.json"
    path.write_bytes(msgspec.json.format(msgspec.json.encode(report), indent=2) + b"\n")
    return path


def run_profile(
    pack: str,
    seed: int,
    calls: int,
    *,
    cache_dir: Path,
    work_dir: Path,
    top: int = 40,
    manifest: Manifest | None = None,
) -> str:
    """cProfile of one in-process shard over the whole input; returns the stats as text. The header
    names ``manifest``'s commit (taken now if not given: pass the one the file will be named by)."""
    manifest = manifest or build_manifest()
    frames_path, sim, _ = ensure_input(cache_dir, pack, seed, calls)
    scorer, _ = _trained(load_policy())  # training is not profiled: it happens once per process
    shutil.rmtree(work_dir, ignore_errors=True)
    profiler = cProfile.Profile()
    t0 = time.perf_counter()
    profiler.enable()
    result = run_shard(str(frames_path), str(work_dir), 0, 1, None, scorer=scorer)
    profiler.disable()
    wall = time.perf_counter() - t0
    shutil.rmtree(work_dir, ignore_errors=True)
    text = io.StringIO()
    header = [
        f"# yuguard profile: {calls} {pack} calls (seed {seed}), {result.frames} frames, one shard",
        f"# git {manifest.git_sha} dirty={manifest.git_dirty}",
        f"# python {manifest.python} on {manifest.platform}",
        f"# wall {wall:.2f} s under cProfile (profiling overhead included); input lines {sim.lines}",
        "",
        "",
    ]
    text.write("\n".join(header))
    for key in ("tottime", "cumulative"):
        text.write(f"## top {top} by {key}\n")
        stats = pstats.Stats(profiler, stream=text)
        stats.sort_stats(key).print_stats(top)
    return text.getvalue()
