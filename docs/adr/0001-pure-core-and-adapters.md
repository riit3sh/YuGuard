# ADR 0001: a pure core, all I/O in adapters

**Status:** accepted (Phase 0)

**Context.** The guard must give the same verdict for the same input wherever it runs: on a
laptop, in CI, on 1, 2 or 4 workers, in any chunking. Graders and auditors must be able to
replay a call and get the same result.

**Decision.** `src/yuguard/core/` holds every decision (normalizer, shield, intents, rules, FSM,
breaker, audit chaining) and is pure: no I/O, logging, print, wall clock, randomness or
environment variables. `tests/architecture/test_core_purity.py` scans its AST for banned imports
and builtins. `src/yuguard/adapters/` does the rest: CLI, JSONL decoding, the audit file,
multiprocessing, scikit-learn training, reports. The classifier enters core only through the
`IntentScorer` protocol.

**Consequences.** Determinism (I8) and replay are properties of the code layout, not of care.
Core is testable without fixtures (Hypothesis runs it directly). The cost: time must arrive as
data (frame `ts`), so calling hours use event time, never `datetime.now()`; trained weights are
passed in, not loaded by core.
