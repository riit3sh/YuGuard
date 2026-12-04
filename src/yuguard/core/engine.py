"""One shard's engine: routes frames to per-call processors and keeps nothing shared between calls.

A process (or a test) runs one ``ShardEngine`` per shard and feeds it only the frames of the calls
that ``shard_of`` assigns to that shard. Every piece of per-call state (ordering buffer, session,
FSM, audit chain) lives in that call's ``CallProcessor``; the only shared object is the immutable
``Pipeline``. So a call's result does not depend on which other calls share its shard or how their
frames interleave with its own (I2), and the shard count does not change any call's result (I8).

``shard_of`` uses blake2b, never the built-in ``hash()``, which is salted per process: every
worker, on every machine, must agree on which shard owns a call.
"""

from __future__ import annotations

import hashlib

from yuguard.core.call import CallProcessor, ClosedCall, Counters, Outputs
from yuguard.core.session import Pipeline
from yuguard.core.types import Frame


def shard_of(call_id: str, shards: int) -> int:
    """Stable shard for a call id: the same on every process, machine and run."""
    if shards < 1:
        msg = "shards must be >= 1"
        raise ValueError(msg)
    digest = hashlib.blake2b(call_id.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") % shards


class ShardEngine:
    def __init__(self, pipe: Pipeline, out: Outputs | None = None) -> None:
        self.pipe = pipe
        self.out = out if out is not None else Outputs()
        self.counters = Counters()
        self._open: dict[str, CallProcessor] = {}
        self._closed: dict[str, ClosedCall] = {}
        self.max_open = 0  # most calls open at once (I2 asserts real concurrency with this)

    @property
    def open_calls(self) -> int:
        return len(self._open)

    def process(self, frame: Frame) -> None:
        self.counters.frames += 1
        call_id = frame.call_id
        closed = self._closed.get(call_id)
        if closed is not None:
            closed.accept(frame, self.out, self.counters)
            return
        proc = self._open.get(call_id)
        if proc is None:
            proc = CallProcessor(self.pipe, call_id, self.counters)
            self._open[call_id] = proc
            self.max_open = max(self.max_open, len(self._open))
        proc.accept(frame, self.out)
        if proc.closed:
            del self._open[call_id]
            self._closed[call_id] = proc.retire(self.out)

    def finish(self) -> None:
        """End of input: close every call still open, in call_id order (deterministic)."""
        for call_id in sorted(self._open):
            proc = self._open.pop(call_id)
            proc.finish(self.out)
            self._closed[call_id] = proc.retire(self.out)

    def heads(self) -> dict[str, tuple[int, str]]:
        """call_id -> (chain length, head hash) for every closed call. With per-call chains this
        is the same whatever the shard count, so it fingerprints the whole audit log."""
        return {cid: (c.chain.length, c.chain.head) for cid, c in self._closed.items()}
