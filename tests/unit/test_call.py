"""Ordering buffer and idempotency (core/call.py, core/engine.py): every anomaly path."""

from __future__ import annotations

import copy
import os
import subprocess
import sys
from datetime import datetime
from functools import cache
from pathlib import Path

import msgspec
import pytest

from tests.factories import DAY_START, DISCLOSURE, CallBuilder, pipeline, policy
from yuguard.core.audit import AuditKind, enc_hook, verify_chain
from yuguard.core.engine import ShardEngine, shard_of
from yuguard.core.policy import StreamConfig
from yuguard.core.redaction import RawText
from yuguard.core.session import Pipeline
from yuguard.core.types import CallEnd, CallStart, Frame, Speaker, Utterance


@cache
def small_pipe() -> Pipeline:
    """Same policy, but at most 2 held-back frames per call."""
    return Pipeline(msgspec.structs.replace(policy(), stream=StreamConfig(max_pending_frames=2)))


def frames() -> list[Frame]:
    """seq 0 call_start, 1..3 agent turns (1 chunk each), 4 call_end."""
    return (
        CallBuilder()
        .agent(DISCLOSURE)
        .agent("let me check that for you")
        .agent("we give you guaranteed returns")
        .end()
    )


def utt(seq: int, text: str = "okay", ts: datetime = DAY_START) -> Utterance:
    return Utterance(
        call_id="c1", seq=seq, ts=ts, speaker=Speaker.CUSTOMER, turn=100 + seq, text=RawText(text), eot=True
    )


def run(stream: list[Frame], pipe: Pipeline | None = None) -> ShardEngine:
    engine = ShardEngine(pipe or pipeline())
    for frame in stream:
        engine.process(frame)
    engine.finish()
    return engine


def anomalies(engine: ShardEngine) -> list[str]:
    return [r.detail for r in engine.out.audit if r.kind is AuditKind.ANOMALY]


def summary_anomalies(engine: ShardEngine) -> tuple[str, ...]:
    (summary,) = engine.out.summaries
    return summary.anomalies


def chain_ok(engine: ShardEngine) -> bool:
    records = [msgspec.to_builtins(r, enc_hook=enc_hook) for r in engine.out.audit]
    head = engine.heads()["c1"]
    return verify_chain(records) is None and (len(records), records[-1]["hash"]) == head


def edited(frame: Frame, text: str) -> Frame:
    assert isinstance(frame, Utterance)
    return msgspec.structs.replace(frame, text=RawText(text))


# ---- duplicates and reordering ----------------------------------------------------------------


def test_in_order_stream_has_no_anomalies() -> None:
    engine = run(frames())
    assert anomalies(engine) == []
    assert summary_anomalies(engine) == ()
    assert (engine.counters.frames, engine.counters.duplicates, engine.counters.orphan_calls) == (5, 0, 0)
    assert chain_ok(engine)


def test_exact_duplicates_are_dropped_and_counted() -> None:
    fs = frames()
    engine = run([*fs[:3], copy.copy(fs[2]), copy.copy(fs[0]), *fs[3:], copy.copy(fs[4]), copy.copy(fs[1])])
    assert engine.counters.duplicates == 4
    assert anomalies(engine) == []
    assert engine.out.audit == run(fs).out.audit


def test_call_start_arriving_last_releases_everything_in_order() -> None:
    fs = frames()
    engine = run([*reversed(fs[1:]), fs[0]])
    assert engine.out.audit == run(fs).out.audit


def test_conflicting_duplicate_keeps_the_first_and_is_an_anomaly() -> None:
    fs = frames()
    engine = run([*fs[:4], edited(fs[3], "your returns are not guaranteed"), fs[4]])
    assert anomalies(engine) == ["CONFLICTING_DUPLICATE"]
    assert summary_anomalies(engine) == ("CONFLICTING_DUPLICATE",)
    assert [v.rule_id for v in engine.out.summaries[0].violations] == ["R04_GUARANTEED_RETURN"]
    assert chain_ok(engine)


def test_conflicting_duplicate_of_a_held_back_frame() -> None:
    fs = frames()
    engine = run([fs[0], fs[2], edited(fs[2], "different"), fs[1], fs[3], fs[4]])
    assert anomalies(engine) == ["CONFLICTING_DUPLICATE"]


def test_conflicting_duplicate_before_call_start_is_recorded_once_it_starts() -> None:
    fs = frames()
    engine = run([fs[1], edited(fs[1], "different"), *fs[2:], fs[0]])
    assert anomalies(engine) == ["CONFLICTING_DUPLICATE"]
    assert chain_ok(engine)


# ---- frames outside the call's seq range ------------------------------------------------------


def test_frames_with_seq_below_call_start() -> None:
    start = CallBuilder().frames[0]
    assert isinstance(start, CallStart)
    late_start = msgspec.structs.replace(start, seq=5)
    engine = run([utt(3), late_start, utt(2), copy.copy(utt(3))])
    assert anomalies(engine) == ["SEQ_BEFORE_START", "SEQ_BEFORE_START", "CALL_WITHOUT_END"]
    assert engine.counters.duplicates == 1
    assert chain_ok(engine)


def test_frames_after_call_end_whether_held_back_or_late() -> None:
    fs = frames()
    held = run([*fs[:4], utt(6), utt(5), fs[4]])  # 5 and 6 wait behind call_end
    late = run([*fs, utt(5), utt(6)])  # 5 and 6 arrive after the call closed
    assert anomalies(held) == anomalies(late) == ["FRAME_AFTER_END", "FRAME_AFTER_END"]
    assert held.out.audit == late.out.audit
    assert chain_ok(held)


def test_duplicates_after_close_are_dropped_silently() -> None:
    fs = frames()
    engine = run([*fs, utt(6), copy.copy(fs[2]), copy.copy(utt(6)), copy.copy(fs[0])])
    assert anomalies(engine) == ["FRAME_AFTER_END"]
    assert engine.counters.duplicates == 3


def test_extra_call_start_inside_the_call() -> None:
    fs = frames()
    start = fs[0]
    assert isinstance(start, CallStart)
    extra = msgspec.structs.replace(start, seq=2)
    stream = [fs[0], fs[1], extra, *(msgspec.structs.replace(f, seq=f.seq + 1) for f in fs[2:])]
    engine = run(stream)
    assert anomalies(engine) == ["EXTRA_CALL_START"]


# ---- gaps and the held-back bound -----------------------------------------------------------


def test_gap_at_end_of_stream_is_skipped_and_the_call_closed() -> None:
    fs = frames()
    engine = run([fs[0], fs[1], fs[3]])  # seq 2 and the call_end never arrive
    assert anomalies(engine) == ["SEQ_GAP missing=2", "CALL_WITHOUT_END"]
    assert summary_anomalies(engine) == ("SEQ_GAP", "CALL_WITHOUT_END")
    assert engine.out.audit[-1].kind is AuditKind.CALL_END
    assert engine.out.audit[-1].seq == 3  # the last frame applied; no seq is invented
    assert chain_ok(engine)


def test_gap_before_call_end_closes_through_the_real_call_end() -> None:
    fs = frames()
    engine = run([fs[0], fs[1], fs[3], fs[4]])  # seq 2 never arrives; call_end (4) is held back
    assert anomalies(engine) == ["SEQ_GAP missing=2"]
    assert engine.out.audit[-1].kind is AuditKind.CALL_END
    assert engine.out.audit[-1].seq == 4
    assert chain_ok(engine)


def test_call_without_end_is_closed_at_end_of_stream() -> None:
    engine = run(frames()[:4])
    assert anomalies(engine) == ["CALL_WITHOUT_END"]
    assert len(engine.out.summaries) == 1


def test_overflow_skips_the_gap_and_a_late_frame_is_not_applied() -> None:
    fs = [*CallBuilder().frames, *(utt(s) for s in range(1, 7)), CallEnd(call_id="c1", seq=7, ts=DAY_START)]
    # seq 1 and 2 are missing while 3, 4, 5 arrive: the third held-back frame exceeds the bound (2).
    engine = run([fs[0], fs[3], fs[4], fs[5], fs[1], fs[6], fs[2], fs[7], copy.copy(fs[1])], small_pipe())
    assert anomalies(engine) == ["SEQ_GAP missing=1-2", "LATE_FRAME", "LATE_FRAME"]
    assert engine.counters.duplicates == 1
    turns = [r.turn for r in engine.out.audit if r.kind is AuditKind.TURN]
    assert turns == [103, 104, 105, 106]  # the late frames 1 and 2 were never applied
    assert chain_ok(engine)


def test_late_frame_for_a_skipped_seq_after_the_call_closed() -> None:
    fs = [*CallBuilder().frames, utt(1), utt(2), utt(3), utt(4), CallEnd(call_id="c1", seq=5, ts=DAY_START)]
    engine = ShardEngine(small_pipe())
    for frame in [fs[0], fs[2], fs[3], fs[4], fs[5], fs[1], copy.copy(fs[1])]:
        engine.process(frame)
    assert anomalies(engine) == ["SEQ_GAP missing=1", "LATE_FRAME"]
    assert engine.counters.duplicates == 1


def test_overflow_before_call_start() -> None:
    fs = frames()
    # 1 and 2 are held back; 3 and 4 exceed the bound (2) and are refused before the call starts.
    engine = run([fs[1], fs[2], fs[3], fs[4], fs[0]], small_pipe())
    assert anomalies(engine) == ["PENDING_OVERFLOW", "PENDING_OVERFLOW", "CALL_WITHOUT_END"]
    assert [r.seq for r in engine.out.audit if r.kind is AuditKind.TURN] == [1, 2]
    assert chain_ok(engine)


def test_refused_frame_inside_a_skipped_gap_stays_a_duplicate() -> None:
    fs = [*CallBuilder().frames, utt(1), utt(2), utt(3), utt(4), CallEnd(call_id="c1", seq=5, ts=DAY_START)]
    engine = ShardEngine(small_pipe())
    # 2 and 3 are held back, 1 is refused (bound 2), then the call starts; 4 and 5 overflow the
    # bound again, so the gap at 1 is skipped. 1 was seen, so it is not "missing".
    for frame in [fs[2], fs[3], fs[1], fs[0], fs[4], fs[5]]:
        engine.process(frame)
    engine.process(copy.copy(fs[1]))  # a late duplicate of the refused frame: no LATE_FRAME
    assert anomalies(engine) == ["PENDING_OVERFLOW", "SEQ_GAP missing=1"]
    assert engine.counters.duplicates == 1


# ---- calls that never start, engine bookkeeping -----------------------------------------------


def test_missing_call_start_is_audited_without_a_summary() -> None:
    fs = frames()
    engine = run(fs[1:])
    assert anomalies(engine) == ["MISSING_CALL_START frames=4"]
    assert engine.out.summaries == []
    assert engine.counters.orphan_calls == 1
    assert engine.out.audit[0].seq == 1
    assert chain_ok(engine)


def test_engine_keeps_calls_apart_and_tracks_peak_concurrency() -> None:
    a = CallBuilder("a").agent(DISCLOSURE).end()
    b = CallBuilder("b").agent("guaranteed returns").end()
    stream = [x for pair in zip(a, b, strict=True) for x in pair]
    engine = ShardEngine(pipeline())
    for frame in stream:
        engine.process(frame)
    assert engine.open_calls == 0
    assert engine.max_open == 2
    by_id = {s.call_id: [v.rule_id for v in s.violations] for s in engine.out.summaries}
    assert by_id == {"a": [], "b": ["R02_DISCLOSURE", "R04_GUARANTEED_RETURN"]}


# ---- sharding ---------------------------------------------------------------------------------


def test_shard_of_is_in_range_and_spreads() -> None:
    shards = [shard_of(f"call-{i}", 4) for i in range(400)]
    assert set(shards) == {0, 1, 2, 3}
    assert min(shards.count(k) for k in range(4)) > 60
    assert {shard_of("x", 1) for _ in range(3)} == {0}
    with pytest.raises(ValueError, match="shards"):
        shard_of("x", 0)


def test_shard_of_is_the_same_in_another_process_with_another_hash_seed() -> None:
    ids = [f"call-{i}" for i in range(50)]
    code = (
        "import sys; from yuguard.core.engine import shard_of; "
        f"print(','.join(str(shard_of(c, 7)) for c in {ids!r}))"
    )
    src = Path(__file__).resolve().parents[2] / "src"
    env = {**os.environ, "PYTHONHASHSEED": "12345", "PYTHONPATH": str(src)}
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, env=env, timeout=60
    )
    assert result.stdout.strip() == ",".join(str(shard_of(c, 7)) for c in ids)
