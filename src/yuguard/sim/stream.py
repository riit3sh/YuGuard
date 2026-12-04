"""Turns simulated calls into one interleaved, imperfect JSONL stream.

Calls are merged by event time (so hundreds overlap, as on a live platform), then a random-pick
buffer reorders lines locally, some lines are delivered twice, and a few truncated copies are
added (malformed input, quarantined by the reader). Labels do not depend on any of this: the
guard's results are invariant to order and duplicates (I3).

Calls are generated lazily in start-time order, so memory holds only the calls in flight.
"""

from __future__ import annotations

import heapq
import random
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Final

import msgspec

from yuguard.sim.generator import CallLabel, Oracle, SimCall, make_call, start_of
from yuguard.sim.pack import Pack

_ENCODER: Final = msgspec.json.Encoder()


class StreamStats(msgspec.Struct, kw_only=True):
    calls: int = 0
    frames: int = 0
    lines: int = 0
    duplicates: int = 0
    malformed: int = 0
    max_in_flight: int = 0


def calls_in_start_order(pack: Pack, oracle: Oracle, seed: int, n_calls: int) -> Iterator[SimCall]:
    order = sorted(range(n_calls), key=lambda i: (start_of(pack, oracle, seed, i), i))
    for i in order:
        yield make_call(pack, oracle, seed, i)


def stream_lines(
    pack: Pack,
    oracle: Oracle,
    seed: int,
    n_calls: int,
    *,
    on_call: Callable[[SimCall], None] | None = None,
    stats: StreamStats | None = None,
) -> Iterator[bytes]:
    """Yield the stream's lines (without newlines). ``on_call`` sees every call (labels, PII)."""
    st = stats if stats is not None else StreamStats()
    rng = random.Random(f"{pack.pack}:{seed}:stream")
    mix = pack.stream
    heap: list[tuple[datetime, int, int, bytes]] = []
    buffer: list[bytes] = []
    in_flight: dict[int, int] = {}  # call order index -> frames still in the heap

    def deliver(line: bytes) -> Iterator[bytes]:
        copies = [line]
        if rng.random() < mix.duplicate_rate:
            copies.append(line)
            st.duplicates += 1
        if rng.random() < mix.malformed_rate:
            copies.append(line[: rng.randrange(1, len(line))])
            st.malformed += 1
        for item in copies:
            buffer.append(item)
            if len(buffer) > mix.shuffle_window:
                k = rng.randrange(len(buffer))
                buffer[k], buffer[-1] = buffer[-1], buffer[k]
                st.lines += 1
                yield buffer.pop()

    def pop_until(limit: datetime | None) -> Iterator[bytes]:
        while heap and (limit is None or heap[0][0] < limit):
            _, order, _, line = heapq.heappop(heap)
            in_flight[order] -= 1
            if not in_flight[order]:
                del in_flight[order]
            yield from deliver(line)

    for order, call in enumerate(calls_in_start_order(pack, oracle, seed, n_calls)):
        yield from pop_until(call.start)
        if on_call is not None:
            on_call(call)
        st.calls += 1
        st.frames += len(call.frames)
        for frame in call.frames:
            heapq.heappush(heap, (frame.ts, order, frame.seq, _ENCODER.encode(frame)))
        in_flight[order] = len(call.frames)
        st.max_in_flight = max(st.max_in_flight, len(in_flight))
    yield from pop_until(None)
    rng.shuffle(buffer)
    st.lines += len(buffer)
    yield from buffer


def label_line(label: CallLabel) -> bytes:
    return _ENCODER.encode(label)
