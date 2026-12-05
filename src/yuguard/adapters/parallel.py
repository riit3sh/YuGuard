"""Parallel audit run: N worker processes, each owning the calls with ``shard_of(call_id, N) == k``.

Each worker reads the whole input, routes every line with a cheap partial decode (call_id only),
fully decodes only its own lines, and writes its own audit file. No frames or per-call state cross
processes, so workers share nothing but the input file and the policy.

Outputs that do not depend on the worker count (compared byte for byte by I8):
``summaries.jsonl`` (sorted by call_id), ``quarantine.jsonl`` (sorted by line), ``audit_heads.json``,
and the circuit breaker's ``breaker_events.jsonl`` and ``breaker.json``, computed after the merge
from the summaries in event-time order.
The per-shard audit files differ in layout by design; their per-call chains do not.

Lines that cannot be routed (bad JSON, no call_id) are quarantined by shard 0 only, so each is
reported exactly once. Workers use the "spawn" start method everywhere, so Linux CI and Windows
behave the same.

With ``measure=True`` a shard also times itself (benchmarks only): the wall time of every
``engine.process`` call, separately for frames that end an agent turn (when the guard decides),
plus time spent routing, decoding, in the engine and writing, CPU time and peak memory.
"""

from __future__ import annotations

import multiprocessing
import shutil
import time
from array import array
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Final

import msgspec

from yuguard.adapters.audit_log import AUDIT_DIR, AuditWriter, HeadsManifest, write_heads
from yuguard.adapters.breaker_run import BREAKER_EVENTS_FILE, BREAKER_FILE, BreakerReport, run_breaker
from yuguard.adapters.jsonl_io import Quarantined, decode_frame, read_lines, route
from yuguard.adapters.policy_files import load_policy
from yuguard.adapters.sysinfo import peak_rss_bytes
from yuguard.adapters.train import train_scorer
from yuguard.core.audit import AuditKind, enc_hook
from yuguard.core.call import Outputs
from yuguard.core.engine import ShardEngine, shard_of
from yuguard.core.scoring import IntentScorer
from yuguard.core.session import Pipeline
from yuguard.core.types import Frame, Speaker, Utterance

SUMMARIES_FILE: Final = "summaries.jsonl"
QUARANTINE_FILE: Final = "quarantine.jsonl"
_PARTS_DIR: Final = ".parts"
_DRAIN_EVERY: Final = 2048  # frames between sink drains (bounds memory per worker)
_ENCODER: Final = msgspec.json.Encoder(enc_hook=enc_hook)


class Tally(msgspec.Struct, frozen=True, kw_only=True):
    """What the guard did, counted (deterministic for a given input, whatever the shard count)."""

    decisions: dict[str, int]  # decision -> call_starts and completed turns that got it
    violations: dict[str, int]  # rule id -> violations
    anomalies: dict[str, int]  # anomaly name -> audited occurrences


class ShardTiming(msgspec.Struct, frozen=True, kw_only=True):
    """Benchmark measurements of one shard (``measure=True``). Latencies are int64 ns, as bytes."""

    wall_s: float
    cpu_s: float
    peak_rss_bytes: int | None
    read_s: float  # partial decode and shard choice of every line, full decode of own lines
    engine_s: float  # engine.process, own frames
    write_s: float  # audit + summary encoding and writing
    frame_ns: bytes  # one per engine.process call
    agent_turn_ns: bytes  # the calls whose frame ended an agent turn


class ShardResult(msgspec.Struct, frozen=True, kw_only=True):
    shard: int
    lines: int  # lines this shard decoded (its own plus, for shard 0, unroutable ones)
    frames: int
    duplicates: int
    quarantined: int
    calls: int
    orphan_calls: int
    audit_records: int
    max_open_calls: int
    heads: dict[str, tuple[int, str]]
    tally: Tally
    timing: ShardTiming | None = None


class RunResult(msgspec.Struct, frozen=True, kw_only=True):
    """Totals of one audit run. Independent of the worker count (I8), so it holds no run settings."""

    frames: int
    duplicates: int
    quarantined: int
    calls: int
    orphan_calls: int
    audit_records: int
    heads_digest: str
    tally: Tally
    breaker: BreakerReport | None = None  # None when the policy has no breaker section
    classifier: bool = False  # the intent classifier fallback was used


class _Counts:
    __slots__ = ("anomalies", "decisions", "violations")

    def __init__(self) -> None:
        self.decisions: Counter[str] = Counter()
        self.violations: Counter[str] = Counter()
        self.anomalies: Counter[str] = Counter()

    def add(self, sink: Outputs) -> None:
        self.decisions.update(d.decision.value for d in sink.decisions)
        self.anomalies.update(r.detail.split(" ", 1)[0] for r in sink.audit if r.kind is AuditKind.ANOMALY)
        self.violations.update(v.rule_id for s in sink.summaries for v in s.violations)

    def tally(self) -> Tally:
        return Tally(
            decisions=dict(sorted(self.decisions.items())),
            violations=dict(sorted(self.violations.items())),
            anomalies=dict(sorted(self.anomalies.items())),
        )


def merge_tallies(tallies: list[Tally]) -> Tally:
    def total(parts: list[Mapping[str, int]]) -> dict[str, int]:
        acc: Counter[str] = Counter()
        for part in parts:
            acc.update(part)
        return dict(sorted(acc.items()))

    return Tally(
        decisions=total([t.decisions for t in tallies]),
        violations=total([t.violations for t in tallies]),
        anomalies=total([t.anomalies for t in tallies]),
    )


class _Meter:
    """Benchmark timers for one shard (only built with ``measure=True``)."""

    __slots__ = ("agent_ns", "engine_ns", "frame_ns", "read_ns", "write_ns")

    def __init__(self) -> None:
        self.read_ns = 0
        self.engine_ns = 0
        self.write_ns = 0
        self.frame_ns: array[int] = array("q")
        self.agent_ns: array[int] = array("q")

    def process(self, engine: ShardEngine, frame: Frame) -> None:
        t0 = time.perf_counter_ns()
        engine.process(frame)
        took = time.perf_counter_ns() - t0
        self.engine_ns += took
        self.frame_ns.append(took)
        if isinstance(frame, Utterance) and frame.eot and frame.speaker is Speaker.AGENT:
            self.agent_ns.append(took)

    def timing(self, wall0: float, cpu0: float) -> ShardTiming:
        return ShardTiming(
            wall_s=time.perf_counter() - wall0,
            cpu_s=time.process_time() - cpu0,
            peak_rss_bytes=peak_rss_bytes(),
            read_s=self.read_ns / 1e9,
            engine_s=self.engine_ns / 1e9,
            write_s=self.write_ns / 1e9,
            frame_ns=self.frame_ns.tobytes(),
            agent_turn_ns=self.agent_ns.tobytes(),
        )


class _Lines:
    __slots__ = ("count",)

    def __init__(self) -> None:
        self.count = 0  # lines this shard took (its own, plus unroutable ones on shard 0)


def _own_frames(
    path: Path,
    shard: int,
    shards: int,
    *,
    quarantined: list[Quarantined],
    lines: _Lines,
    meter: _Meter | None,
) -> Iterator[Frame]:
    """This shard's frames, in input order. Bad lines go to ``quarantined``.

    Every worker routes every line, so the shard of each call id is computed once per worker and
    then looked up (profile, Phase 4: blake2b per line was a top cost with several workers).
    """
    clock = time.perf_counter_ns
    shard_by_call: dict[str, int] = {}
    for line_no, line in read_lines(path):
        t0 = clock()
        owner = route(line, line_no)
        if isinstance(owner, Quarantined):
            if shard == 0:
                lines.count += 1
                quarantined.append(owner)
            continue
        owner_shard = shard_by_call.get(owner)
        if owner_shard is None:
            owner_shard = shard_by_call[owner] = shard_of(owner, shards)
        if owner_shard != shard:
            if meter is not None:
                meter.read_ns += clock() - t0
            continue
        lines.count += 1
        frame = decode_frame(line, line_no)
        if meter is not None:
            meter.read_ns += clock() - t0
        if isinstance(frame, Quarantined):
            quarantined.append(frame)
            continue
        yield frame


def run_shard(
    input_path: str,
    out_dir: str,
    shard: int,
    shards: int,
    policy_path: str | None,
    *,
    measure: bool = False,
    scorer: IntentScorer | None = None,
) -> ShardResult:
    """Process one shard end to end. Top-level so "spawn" workers can import it (the scorer, if
    any, is trained once by the parent and pickled to each worker)."""
    wall0, cpu0 = time.perf_counter(), time.process_time()
    out = Path(out_dir)
    engine = ShardEngine(Pipeline(load_policy(Path(policy_path) if policy_path else None), scorer))
    parts = out / _PARTS_DIR
    parts.mkdir(parents=True, exist_ok=True)
    quarantined: list[Quarantined] = []
    counts = _Counts()
    lines = _Lines()
    meter = _Meter() if measure else None
    audit_path = out / AUDIT_DIR / f"shard-{shard:02d}-of-{shards:02d}.jsonl"
    with AuditWriter(audit_path) as audit, (parts / f"summaries-{shard:02d}.jsonl").open("wb") as summaries:

        def drain(sink: Outputs) -> None:
            t0 = time.perf_counter_ns()
            counts.add(sink)
            for record in sink.audit:
                audit.write(record)
            for summary in sink.summaries:
                summaries.write(_ENCODER.encode(summary) + b"\n")
            sink.clear()
            if meter is not None:
                meter.write_ns += time.perf_counter_ns() - t0

        for n, frame in enumerate(
            _own_frames(Path(input_path), shard, shards, quarantined=quarantined, lines=lines, meter=meter), 1
        ):
            if meter is None:
                engine.process(frame)
            else:
                meter.process(engine, frame)
            if n % _DRAIN_EVERY == 0:
                drain(engine.out)
        t_end = time.perf_counter_ns()
        engine.finish()
        if meter is not None:
            meter.engine_ns += time.perf_counter_ns() - t_end
        drain(engine.out)
        written = audit.written
    (parts / f"quarantine-{shard:02d}.jsonl").write_bytes(
        b"".join(_ENCODER.encode(q) + b"\n" for q in quarantined)
    )
    heads = engine.heads()
    return ShardResult(
        shard=shard,
        lines=lines.count,
        frames=engine.counters.frames,
        duplicates=engine.counters.duplicates,
        quarantined=len(quarantined),
        calls=len(heads),
        orphan_calls=engine.counters.orphan_calls,
        audit_records=written,
        max_open_calls=engine.max_open,
        heads=heads,
        tally=counts.tally(),
        timing=meter.timing(wall0, cpu0) if meter is not None else None,
    )


def _merge_sorted(parts: list[Path], target: Path, key: Callable[[bytes], tuple[int, str]]) -> None:
    """Concatenate JSONL parts into ``target``, sorted by ``key`` (deterministic)."""
    rows: list[tuple[tuple[int, str], bytes]] = []
    for part in parts:
        with part.open("rb") as fh:
            rows.extend((key(line), line) for line in fh if line.strip())
    rows.sort(key=lambda row: row[0])
    target.write_bytes(b"".join(line for _, line in rows))


class _CallKey(msgspec.Struct):
    call_id: str


class _LineKey(msgspec.Struct):
    line: int


_CALL_KEY: Final = msgspec.json.Decoder(_CallKey)
_LINE_KEY: Final = msgspec.json.Decoder(_LineKey)


def _by_call(line: bytes) -> tuple[int, str]:
    return 0, _CALL_KEY.decode(line).call_id


def _by_line(line: bytes) -> tuple[int, str]:
    return _LINE_KEY.decode(line).line, ""


def audit_run(
    input_path: Path,
    out_dir: Path,
    workers: int,
    policy_path: Path | None = None,
    *,
    classifier: bool = True,
    scorer: IntentScorer | None = None,
) -> RunResult:
    """Audit a JSONL file with ``workers`` shards. Clears this run's previous outputs in ``out_dir``.

    The policy's classifier fallback is used unless ``classifier`` is False (an ablation switch);
    it is trained on dev calls here unless a trained ``scorer`` is passed in."""
    result, _ = audit_run_detailed(
        input_path, out_dir, workers, policy_path, classifier=classifier, scorer=scorer
    )
    return result


def audit_run_detailed(
    input_path: Path,
    out_dir: Path,
    workers: int,
    policy_path: Path | None = None,
    *,
    measure: bool = False,
    classifier: bool = True,
    scorer: IntentScorer | None = None,
) -> tuple[RunResult, list[ShardResult]]:
    """``audit_run`` that also returns every shard's result (and timings with ``measure``)."""
    if workers < 1:
        msg = "workers must be >= 1"
        raise ValueError(msg)
    policy = load_policy(policy_path)
    if not classifier or policy.classifier is None:
        scorer = None
    elif scorer is None:
        scorer = train_scorer(policy)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in (out_dir / AUDIT_DIR, out_dir / _PARTS_DIR):
        shutil.rmtree(stale, ignore_errors=True)
    for stale_file in (BREAKER_EVENTS_FILE, BREAKER_FILE):
        (out_dir / stale_file).unlink(missing_ok=True)
    args = [
        (str(input_path), str(out_dir), k, workers, str(policy_path) if policy_path else None)
        for k in range(workers)
    ]
    if workers == 1:
        results = [run_shard(*args[0], measure=measure, scorer=scorer)]
    else:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            futures = [pool.submit(run_shard, *a, measure=measure, scorer=scorer) for a in args]
            results = [f.result() for f in futures]

    parts = out_dir / _PARTS_DIR
    _merge_sorted(sorted(parts.glob("summaries-*.jsonl")), out_dir / SUMMARIES_FILE, _by_call)
    _merge_sorted(sorted(parts.glob("quarantine-*.jsonl")), out_dir / QUARANTINE_FILE, _by_line)
    shutil.rmtree(parts)
    heads: dict[str, tuple[int, str]] = {}
    for r in results:
        heads.update(r.heads)
    manifest: HeadsManifest = write_heads(out_dir, heads)
    breaker_cfg = policy.breaker
    breaker = run_breaker(out_dir / SUMMARIES_FILE, out_dir, breaker_cfg) if breaker_cfg is not None else None
    run = RunResult(
        frames=sum(r.frames for r in results),
        duplicates=sum(r.duplicates for r in results),
        quarantined=sum(r.quarantined for r in results),
        calls=len(heads),
        orphan_calls=sum(r.orphan_calls for r in results),
        audit_records=sum(r.audit_records for r in results),
        heads_digest=manifest.digest,
        tally=merge_tallies([r.tally for r in results]),
        breaker=breaker,
        classifier=scorer is not None,
    )
    return run, results
