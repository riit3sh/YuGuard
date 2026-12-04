"""Parallel audit run: N worker processes, each owning the calls with ``shard_of(call_id, N) == k``.

Each worker reads the whole input, routes every line with a cheap partial decode (call_id only),
fully decodes only its own lines, and writes its own audit file. No frames or per-call state cross
processes, so workers share nothing but the input file and the policy.

Outputs that do not depend on the worker count (compared byte for byte by I8):
``summaries.jsonl`` (sorted by call_id), ``quarantine.jsonl`` (sorted by line), ``audit_heads.json``.
The per-shard audit files differ in layout by design; their per-call chains do not.

Lines that cannot be routed (bad JSON, no call_id) are quarantined by shard 0 only, so each is
reported exactly once. Workers use the "spawn" start method everywhere, so Linux CI and Windows
behave the same.
"""

from __future__ import annotations

import multiprocessing
import shutil
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Final

import msgspec

from yuguard.adapters.audit_log import AUDIT_DIR, AuditWriter, HeadsManifest, write_heads
from yuguard.adapters.jsonl_io import Quarantined, decode_frame, read_lines, route
from yuguard.adapters.policy_files import load_policy
from yuguard.core.audit import enc_hook
from yuguard.core.call import Outputs
from yuguard.core.engine import ShardEngine, shard_of
from yuguard.core.session import Pipeline

SUMMARIES_FILE: Final = "summaries.jsonl"
QUARANTINE_FILE: Final = "quarantine.jsonl"
_PARTS_DIR: Final = ".parts"
_DRAIN_EVERY: Final = 2048  # frames between sink drains (bounds memory per worker)
_ENCODER: Final = msgspec.json.Encoder(enc_hook=enc_hook)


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


class RunResult(msgspec.Struct, frozen=True, kw_only=True):
    workers: int
    frames: int
    duplicates: int
    quarantined: int
    calls: int
    orphan_calls: int
    audit_records: int
    heads_digest: str


def run_shard(input_path: str, out_dir: str, shard: int, shards: int, policy_path: str | None) -> ShardResult:
    """Process one shard end to end. Top-level so "spawn" workers can import it."""
    out = Path(out_dir)
    pipe = Pipeline(load_policy(Path(policy_path) if policy_path else None))
    engine = ShardEngine(pipe)
    parts = out / _PARTS_DIR
    parts.mkdir(parents=True, exist_ok=True)
    quarantined: list[Quarantined] = []
    lines = 0
    audit_path = out / AUDIT_DIR / f"shard-{shard:02d}-of-{shards:02d}.jsonl"
    with AuditWriter(audit_path) as audit, (parts / f"summaries-{shard:02d}.jsonl").open("wb") as summaries:

        def drain(sink: Outputs) -> None:
            for record in sink.audit:
                audit.write(record)
            for summary in sink.summaries:
                summaries.write(_ENCODER.encode(summary) + b"\n")
            sink.clear()

        for line_no, line in read_lines(Path(input_path)):
            owner = route(line, line_no)
            if isinstance(owner, Quarantined):
                if shard == 0:
                    lines += 1
                    quarantined.append(owner)
                continue
            if shard_of(owner, shards) != shard:
                continue
            lines += 1
            frame = decode_frame(line, line_no)
            if isinstance(frame, Quarantined):
                quarantined.append(frame)
                continue
            engine.process(frame)
            if lines % _DRAIN_EVERY == 0:
                drain(engine.out)
        engine.finish()
        drain(engine.out)
        written = audit.written
    (parts / f"quarantine-{shard:02d}.jsonl").write_bytes(
        b"".join(_ENCODER.encode(q) + b"\n" for q in quarantined)
    )
    heads = engine.heads()
    return ShardResult(
        shard=shard,
        lines=lines,
        frames=engine.counters.frames,
        duplicates=engine.counters.duplicates,
        quarantined=len(quarantined),
        calls=len(heads),
        orphan_calls=engine.counters.orphan_calls,
        audit_records=written,
        max_open_calls=engine.max_open,
        heads=heads,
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


def audit_run(input_path: Path, out_dir: Path, workers: int, policy_path: Path | None = None) -> RunResult:
    """Audit a JSONL file with ``workers`` shards. Clears this run's previous outputs in ``out_dir``."""
    if workers < 1:
        msg = "workers must be >= 1"
        raise ValueError(msg)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in (out_dir / AUDIT_DIR, out_dir / _PARTS_DIR):
        shutil.rmtree(stale, ignore_errors=True)
    args = [
        (str(input_path), str(out_dir), k, workers, str(policy_path) if policy_path else None)
        for k in range(workers)
    ]
    if workers == 1:
        results = [run_shard(*args[0])]
    else:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
            results = list(pool.map(run_shard, *zip(*args, strict=True)))

    parts = out_dir / _PARTS_DIR
    _merge_sorted(sorted(parts.glob("summaries-*.jsonl")), out_dir / SUMMARIES_FILE, _by_call)
    _merge_sorted(sorted(parts.glob("quarantine-*.jsonl")), out_dir / QUARANTINE_FILE, _by_line)
    shutil.rmtree(parts)
    heads: dict[str, tuple[int, str]] = {}
    for r in results:
        heads.update(r.heads)
    manifest: HeadsManifest = write_heads(out_dir, heads)
    return RunResult(
        workers=workers,
        frames=sum(r.frames for r in results),
        duplicates=sum(r.duplicates for r in results),
        quarantined=sum(r.quarantined for r in results),
        calls=len(heads),
        orphan_calls=sum(r.orphan_calls for r in results),
        audit_records=sum(r.audit_records for r in results),
        heads_digest=manifest.digest,
    )
