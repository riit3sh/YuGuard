"""I3 Idempotent: any shuffle plus duplication of a stream's frames gives the same result.

Hypothesis builds 1-3 random calls (tests/callgen.py), duplicates any frames any number of times
(as equal copies, not the same objects), shuffles the whole stream, and feeds it to the engine.
Asserted, per call: decisions, audit records (so the audit chain) and summary equal those of the
in-order stream without duplicates; every duplicate is counted and dropped; nothing is reported
as an anomaly. Also checked with 2 shards, since routing must not depend on arrival order.

Scope (docs/invariants.md): well-formed calls whose reordering distance stays within
``stream.max_pending_frames`` (the policy's bound on held-back frames); duplicates are
byte-identical frames. Conflicting duplicates, gaps and overflow are anomalies, tested in
tests/unit/test_call.py.
"""

from __future__ import annotations

import copy
import random

from hypothesis import given
from hypothesis import strategies as st

from tests.callgen import by_call, random_call, run_frames
from tests.factories import pipeline
from yuguard.core.types import Frame


@st.composite
def streams(draw: st.DrawFn) -> tuple[list[Frame], list[Frame], int]:
    """(in-order frames, shuffled stream with duplicates, number of duplicates added)."""
    rng: random.Random = draw(st.randoms(use_true_random=False))
    n_calls = draw(st.integers(1, 3))
    frames = [f for i in range(n_calls) for f in random_call(rng, i)]
    picks = draw(st.lists(st.integers(0, len(frames) - 1), max_size=2 * len(frames)))
    stream = frames + [copy.copy(frames[i]) for i in picks]
    return frames, draw(st.permutations(stream)), len(picks)


@given(streams(), st.sampled_from([1, 2]))
def test_any_shuffle_and_duplication_gives_the_same_result(
    case: tuple[list[Frame], list[Frame], int], shards: int
) -> None:
    in_order, shuffled, n_dups = case
    expected, _ = run_frames(pipeline(), in_order)
    got, engines = run_frames(pipeline(), shuffled, shards=shards)

    assert by_call(got) == by_call(expected)
    assert sum(e.counters.duplicates for e in engines) == n_dups
    assert all(s.anomalies == () for s in got.summaries)
    assert len(got.summaries) == len({f.call_id for f in in_order})


def test_reversed_stream_with_every_frame_twice() -> None:
    """The worst ordering spelled out: call_end first, call_start last, everything doubled."""
    frames = random_call(random.Random(3), 0)
    stream = [g for f in reversed(frames) for g in (f, copy.copy(f))]
    expected, _ = run_frames(pipeline(), frames)
    got, engines = run_frames(pipeline(), stream)
    assert by_call(got) == by_call(expected)
    assert engines[0].counters.duplicates == len(frames)
