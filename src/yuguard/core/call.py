"""Per-call ordering and idempotency: the first pipeline step, in front of ``CallSession``.

Idempotency key is ``(call_id, seq)``. For one call, ``CallProcessor``:
- drops an exact duplicate silently (counted in the engine stats, not an anomaly);
- records a CONFLICTING_DUPLICATE anomaly for a different frame with an already-seen seq, and
  keeps the first one (an inline guard cannot take back a decision it already made);
- holds back frames that arrive ahead of a missing seq and applies them in seq order once it
  arrives, so any reordering gives the same result (I3);
- bounds that hold-back: past ``max_pending_frames`` the gap is skipped (SEQ_GAP) and a frame
  arriving later for a skipped seq is a LATE_FRAME anomaly, not applied;
- holds every frame until the call_start arrives (its seq is the call's first); frames with a
  lower seq are SEQ_BEFORE_START anomalies.

Once the session has closed, the processor is replaced by a small ``ClosedCall`` that keeps only
the audit chain and the seq bookkeeping, so late duplicates are still dropped and later frames
still audited (FRAME_AFTER_END) without keeping the call's turns in memory. A closed call cannot
compare a late duplicate's content (the frames are gone), so a conflicting duplicate that arrives
after the call closed is dropped like an exact one; this is stated in docs/invariants.md (I3).

All bookkeeping uses ``seq`` and the frames' own ``ts``; arrival time is never read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from yuguard.core.audit import AuditChain, AuditRecord
from yuguard.core.session import CallSession, Pipeline, StepOutput, anomaly_record
from yuguard.core.types import CallStart, CallSummary, Frame, GuardDecision

_NO_SEQS: Final[frozenset[int]] = frozenset()


class Outputs:
    """Sink the engine writes into; the caller drains it (keeps per-frame allocation low)."""

    __slots__ = ("audit", "decisions", "summaries")

    def __init__(self) -> None:
        self.decisions: list[GuardDecision] = []
        self.audit: list[AuditRecord] = []
        self.summaries: list[CallSummary] = []

    def add(self, step: StepOutput) -> None:
        self.decisions.extend(step.decisions)
        self.audit.extend(step.audit)
        if step.summary is not None:
            self.summaries.append(step.summary)

    def clear(self) -> None:
        self.decisions.clear()
        self.audit.clear()
        self.summaries.clear()


class Counters:
    """Engine-level counts that are not per-call anomalies."""

    __slots__ = ("duplicates", "frames", "orphan_calls")

    def __init__(self) -> None:
        self.frames = 0
        self.duplicates = 0  # exact duplicates dropped (benign at-least-once delivery)
        self.orphan_calls = 0  # call ids whose call_start never arrived


class CallProcessor:
    """Ordering buffer + session for one open call."""

    __slots__ = (
        "_counters",
        "_early",
        "_last",
        "_max_pending",
        "_missing",
        "_next",
        "_pending",
        "_pipe",
        "_seen",
        "_session",
        "call_id",
    )

    def __init__(self, pipe: Pipeline, call_id: str, counters: Counters) -> None:
        self._pipe = pipe
        self.call_id = call_id
        self._counters = counters
        self._max_pending = pipe.policy.stream.max_pending_frames
        self._session: CallSession | None = None
        self._pending: dict[int, Frame] = {}  # seq -> frame held back
        self._seen: dict[int, Frame] = {}  # seq -> frame applied or rejected (for duplicate checks)
        self._missing: set[int] = set()  # seqs skipped over by a SEQ_GAP
        self._early: list[tuple[int, datetime, str]] = []  # anomalies found before call_start
        self._next = 0  # next seq to apply (valid once the session exists)
        self._last: tuple[int, datetime] = (0, datetime.min)  # seq, ts of the last frame applied

    @property
    def closed(self) -> bool:
        return self._session is not None and self._session.closed

    def accept(self, frame: Frame, out: Outputs) -> None:
        seq = frame.seq
        known = self._seen.get(seq)
        if known is None:
            known = self._pending.get(seq)
        if known is not None:
            if known == frame:
                self._counters.duplicates += 1
            else:
                self._anomaly(frame, "CONFLICTING_DUPLICATE", out)
            return
        session = self._session
        if session is None:
            if isinstance(frame, CallStart):
                self._open(frame, out)
            elif len(self._pending) >= self._max_pending:
                self._seen[seq] = frame
                self._early.append((seq, frame.ts, "PENDING_OVERFLOW"))
            else:
                self._pending[seq] = frame
            return
        if seq < self._next:
            self._seen[seq] = frame
            name = "LATE_FRAME" if seq in self._missing else "SEQ_BEFORE_START"
            self._missing.discard(seq)
            out.add(session.anomaly(seq, frame.ts, name))
            return
        self._pending[seq] = frame
        self._drain(out)
        while len(self._pending) > self._max_pending and not self.closed:
            self._skip_gap(out)

    def finish(self, out: Outputs) -> None:
        """End of stream: apply what is held back (skipping gaps), then close the call."""
        session = self._session
        if session is None:
            return
        while self._pending and not self.closed:
            self._skip_gap(out)
        if not self.closed:
            out.add(session.end_without_call_end(*self._last))

    def retire(self, out: Outputs) -> ClosedCall:
        """Turn a closed (or never-started) call into its tombstone; frames still held back are
        audited as FRAME_AFTER_END (or the call as MISSING_CALL_START)."""
        session = self._session
        if session is None:
            chain = AuditChain(self.call_id, self._pipe.policy.version)
            frames = [*self._pending.values(), *self._seen.values()]
            first = min(frames, key=lambda f: f.seq)
            out.audit.append(
                anomaly_record(chain, first.seq, first.ts, "MISSING_CALL_START", f"frames={len(frames)}")
            )
            self._counters.orphan_calls += 1
            seen = set(self._seen) | set(self._pending)
            return ClosedCall(chain, start=-1, end=-1, missing=_NO_SEQS, beyond=seen)
        start = session.start_seq
        before = {s for s in self._seen if s < start}
        tomb = ClosedCall(
            session.chain, start=start, end=self._next - 1, missing=frozenset(self._missing), beyond=before
        )
        for seq in sorted(self._pending):
            tomb.accept(self._pending[seq], out, self._counters)
        return tomb

    # ---- internals ------------------------------------------------------------------------
    def _open(self, start: CallStart, out: Outputs) -> None:
        session, first = self._pipe.open_call(start)
        self._session = session
        self._seen[start.seq] = start
        self._next = start.seq + 1
        self._last = (start.seq, start.ts)
        out.add(first)
        for seq, ts, name in self._early:
            out.add(session.anomaly(seq, ts, name))
        self._early.clear()
        for seq in sorted(s for s in self._pending if s < start.seq):
            frame = self._pending.pop(seq)
            self._seen[seq] = frame
            out.add(session.anomaly(seq, frame.ts, "SEQ_BEFORE_START"))
        self._drain(out)

    def _drain(self, out: Outputs) -> None:
        session = self._session
        assert session is not None  # noqa: S101
        while not session.closed and self._next in self._pending:
            frame = self._pending.pop(self._next)
            self._seen[self._next] = frame
            self._next += 1
            self._last = (frame.seq, frame.ts)
            if isinstance(frame, CallStart):
                out.add(session.anomaly(frame.seq, frame.ts, "EXTRA_CALL_START"))
            else:
                out.add(session.process(frame))

    def _skip_gap(self, out: Outputs) -> None:
        session = self._session
        assert session is not None  # noqa: S101
        lowest = min(self._pending)
        first = self._pending[lowest]
        self._missing.update(s for s in range(self._next, lowest) if s not in self._seen)
        detail = f"missing={self._next}" if lowest == self._next + 1 else f"missing={self._next}-{lowest - 1}"
        out.add(session.anomaly(lowest, first.ts, "SEQ_GAP", detail))
        self._next = lowest
        self._drain(out)

    def _anomaly(self, frame: Frame, name: str, out: Outputs) -> None:
        if self._session is None:
            self._early.append((frame.seq, frame.ts, name))
        else:
            out.add(self._session.anomaly(frame.seq, frame.ts, name))


class ClosedCall:
    """What is kept of a call after it closed: its chain and which seqs it has seen."""

    __slots__ = ("_beyond", "_end", "_missing", "_start", "chain")

    def __init__(
        self,
        chain: AuditChain,
        *,
        start: int,
        end: int,
        missing: frozenset[int],
        beyond: set[int] | None = None,
    ) -> None:
        self.chain = chain
        self._start = start
        self._end = end
        self._missing = missing  # seqs in [start, end] never applied (skipped gaps)
        self._beyond = beyond or None  # seqs outside [start, end] already audited (None = empty)

    def accept(self, frame: Frame, out: Outputs, counters: Counters) -> None:
        seq = frame.seq
        in_range = self._start <= seq <= self._end
        if (in_range and seq not in self._missing) or (self._beyond is not None and seq in self._beyond):
            counters.duplicates += 1
            return
        if in_range:
            self._missing = self._missing - {seq}
            name = "LATE_FRAME"
        else:
            name = "FRAME_AFTER_END" if seq > self._end else "SEQ_BEFORE_START"
        if self._beyond is None:
            self._beyond = set()
        self._beyond.add(seq)
        out.audit.append(anomaly_record(self.chain, seq, frame.ts, name))
