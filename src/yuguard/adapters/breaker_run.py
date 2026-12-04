"""Runs the circuit breaker over an audit's finished calls: ``summaries.jsonl`` -> ``breaker_events.jsonl``
and ``breaker.json``.

The breaker is one aggregator over all shards, so it runs after the shard summaries are merged.
Calls are fed in event-time order ``(end_ts, call_id)``, which does not depend on the worker count
or on input order, so both files are deterministic (I8). They hold versions, call ids, timestamps
and counts only: no text.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Final

import msgspec

from yuguard.core.breaker import BreakerConfig, BreakerEvent, CallOutcome, CircuitBreaker, VersionStats

BREAKER_EVENTS_FILE: Final = "breaker_events.jsonl"
BREAKER_FILE: Final = "breaker.json"
_ENCODER: Final = msgspec.json.Encoder(order="deterministic")  # sets sorted: no hash-seed dependence


class _Violation(msgspec.Struct):
    rule_id: str


class _Summary(msgspec.Struct):
    call_id: str
    agent_version: str
    start_ts: datetime
    end_ts: datetime
    violations: list[_Violation]


class BreakerReport(msgspec.Struct, frozen=True, kw_only=True):
    """The configuration used (count_rules sorted, so no output depends on set order) and results."""

    count_rules: tuple[str, ...]
    threshold: float
    z: float
    window_calls: int
    min_calls: int
    cooldown_minutes: float
    events: int  # state changes, one line each in breaker_events.jsonl
    versions: tuple[VersionStats, ...]


def read_outcomes(summaries: Path) -> list[CallOutcome]:
    """Every finished call of an audit, in the order the breaker must see them."""
    decoder = msgspec.json.Decoder(_Summary)
    with summaries.open("rb") as fh:
        rows = [decoder.decode(line) for line in fh if line.strip()]
    outcomes = [
        CallOutcome(
            call_id=s.call_id,
            agent_version=s.agent_version,
            start_ts=s.start_ts,
            end_ts=s.end_ts,
            rule_ids=frozenset(v.rule_id for v in s.violations),
        )
        for s in rows
    ]
    outcomes.sort(key=lambda o: (o.end_ts, o.call_id))
    return outcomes


def run_breaker(summaries: Path, out_dir: Path, cfg: BreakerConfig) -> BreakerReport:
    breaker = CircuitBreaker(cfg)
    events: list[BreakerEvent] = []
    for outcome in read_outcomes(summaries):
        events.extend(breaker.observe(outcome))
    (out_dir / BREAKER_EVENTS_FILE).write_bytes(b"".join(_ENCODER.encode(e) + b"\n" for e in events))
    report = BreakerReport(
        count_rules=tuple(sorted(cfg.count_rules)),
        threshold=cfg.threshold,
        z=cfg.z,
        window_calls=cfg.window_calls,
        min_calls=cfg.min_calls,
        cooldown_minutes=cfg.cooldown_minutes,
        events=len(events),
        versions=tuple(breaker.stats()),
    )
    (out_dir / BREAKER_FILE).write_bytes(msgspec.json.format(_ENCODER.encode(report), indent=2) + b"\n")
    return report
