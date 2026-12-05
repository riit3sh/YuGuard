# ADR 0004: stable-hash sharding, (call_id, seq) idempotency, event time

**Status:** accepted (Phase 3)

**Context.** Frames for 100k calls a day arrive interleaved, duplicated and out of order. A
call's state must never mix with another's (I2), and a retry must never double-count (I3).

**Decision.** A call is owned by exactly one shard, `blake2b(call_id) % N`; Python's built-in
`hash()` is salted per process and would move calls between runs. Each call keeps an ordering
buffer keyed by `seq`: duplicates are dropped (a conflicting duplicate is an anomaly), frames ahead
of a gap are held and applied in order, and past `max_pending_frames` the gap is skipped with a
SEQ_GAP anomaly, so memory per call is bounded. All logic uses the frame `ts`; finished calls reach
the breaker in event-time order, so its trips do not depend on worker timing.

**Consequences.** Output is identical across worker counts and shuffles (I2, I3, I8 tested with
Hypothesis and real worker pools). The cost: every worker reads every input line to route it (about
1 us per line, `docs/PERF.md`); at 10x scale the input should be partitioned by call_id upstream.
