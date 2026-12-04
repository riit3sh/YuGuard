"""I2 Zero cross-call leakage: 1000 interleaved concurrent calls give, per call, exactly the result
each call gives when run alone.

1000 random calls (tests/callgen.py: every must-tier rule, negations, triggers, PII, amounts,
random chunking) are first run one at a time through a fresh engine ("isolated"). Their frames are
then interleaved at random (each call's own frames stay in order) and fed through 1, 2 and 4 shard
engines. Asserted:
- every call's decisions, audit records and summary are equal to its isolated result;
- at least 500 calls were open at the same time (real concurrency, measured by the engines);
- no audit text or evidence of a call contains another call's canary word.
The multiprocess test repeats this through the real worker pool (``yuguard audit --workers``)
and compares the summaries file and the audit chain heads with the isolated run.
"""

from __future__ import annotations

import random
import re
from pathlib import Path

import msgspec
import pytest

from tests.callgen import PerCall, by_call, canary, frame_line, random_call, run_frames
from tests.factories import pipeline
from yuguard.adapters.audit_log import heads_manifest, verify_log
from yuguard.adapters.parallel import SUMMARIES_FILE, audit_run
from yuguard.core.audit import enc_hook
from yuguard.core.engine import ShardEngine, shard_of
from yuguard.core.types import Frame

N_CALLS = 1000
SEED = 20261204
CANARY_RE = re.compile(r"\bzq[a-z]{4}\b")


def _calls() -> list[list[Frame]]:
    rng = random.Random(SEED)
    return [random_call(rng, i) for i in range(N_CALLS)]


def _interleave(calls: list[list[Frame]], seed: int) -> list[Frame]:
    """Random interleaving that keeps each call's own frame order."""
    rng = random.Random(seed)
    queues = [list(reversed(c)) for c in calls]
    live = list(range(len(queues)))
    stream: list[Frame] = []
    while live:
        k = rng.randrange(len(live))
        q = queues[live[k]]
        stream.append(q.pop())
        if not q:
            live[k] = live[-1]
            live.pop()
    return stream


def _isolated(calls: list[list[Frame]]) -> tuple[dict[str, PerCall], dict[str, tuple[int, str]]]:
    results: dict[str, PerCall] = {}
    heads: dict[str, tuple[int, str]] = {}
    for frames in calls:
        out, engines = run_frames(pipeline(), frames)
        results.update(by_call(out))
        heads.update(engines[0].heads())
    return results, heads


@pytest.fixture(scope="module")
def calls() -> list[list[Frame]]:
    return _calls()


@pytest.fixture(scope="module")
def isolated(calls: list[list[Frame]]) -> tuple[dict[str, PerCall], dict[str, tuple[int, str]]]:
    return _isolated(calls)


class Interleaved:
    """One interleaved run through ``shards`` engines."""

    def __init__(self, calls: list[list[Frame]], shards: int) -> None:
        engines = [ShardEngine(pipeline()) for _ in range(shards)]
        self.peak = 0
        for frame in _interleave(calls, seed=SEED + shards):
            engines[shard_of(frame.call_id, shards)].process(frame)
            self.peak = max(self.peak, sum(e.open_calls for e in engines))
        self.results: dict[str, PerCall] = {}
        self.heads: dict[str, tuple[int, str]] = {}
        for engine in engines:
            engine.finish()
            self.results.update(by_call(engine.out))
            self.heads.update(engine.heads())


@pytest.fixture(scope="module")
def interleaved(calls: list[list[Frame]]) -> dict[int, Interleaved]:
    return {shards: Interleaved(calls, shards) for shards in (1, 2, 4)}


@pytest.mark.parametrize("shards", [1, 2, 4])
def test_interleaved_equals_isolated(
    interleaved: dict[int, Interleaved],
    isolated: tuple[dict[str, PerCall], dict[str, tuple[int, str]]],
    shards: int,
) -> None:
    run = interleaved[shards]
    assert run.peak >= 500, f"only {run.peak} calls were open at once"
    expected, expected_heads = isolated
    assert run.results.keys() == expected.keys()
    leaks = [cid for cid in expected if run.results[cid] != expected[cid]]
    assert leaks == [], f"{len(leaks)} calls differ from their isolated run, first: {leaks[:3]}"
    assert run.heads == expected_heads


def test_no_call_sees_another_calls_canary(interleaved: dict[int, Interleaved]) -> None:
    own = {f"call-{i:05d}": canary(i) for i in range(N_CALLS)}
    seen = 0
    for call_id, result in interleaved[1].results.items():
        for record in result.audit:
            texts = [record.text, *(v.evidence for v in record.violations)]
            found = {m for t in texts for m in CANARY_RE.findall(t)}
            assert found <= {own[call_id]}, call_id
            seen += len(found)
    assert seen > N_CALLS  # canaries really reach the audit text


@pytest.mark.parametrize("workers", [1, 2, 4])
def test_worker_pool_equals_isolated(
    calls: list[list[Frame]],
    isolated: tuple[dict[str, PerCall], dict[str, tuple[int, str]]],
    tmp_path: Path,
    workers: int,
) -> None:
    src = tmp_path / "frames.jsonl"
    src.write_bytes(b"".join(frame_line(f) + b"\n" for f in _interleave(calls, seed=SEED)))
    result = audit_run(src, tmp_path / "out", workers=workers)

    expected, expected_heads = isolated
    assert result.calls == N_CALLS
    assert result.heads_digest == heads_manifest(expected_heads).digest
    lines = [
        msgspec.json.encode(pc.summaries[0], enc_hook=enc_hook) + b"\n" for _, pc in sorted(expected.items())
    ]
    assert (tmp_path / "out" / SUMMARIES_FILE).read_bytes() == b"".join(lines)
    assert verify_log(tmp_path / "out") == []
