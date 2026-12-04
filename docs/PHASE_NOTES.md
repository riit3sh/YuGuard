# Phase notes

A 5-line summary after each phase: what was built, where, why, how to test, what to read first.

## Phase 0: skeleton, pinning, Docker, CI (gate passed: CI run 47353356093 green on ef27f0c)
1. **Built:** a uv-locked Python 3.12 project (`pyproject.toml`, `uv.lock`), package `src/yuguard/` split into `core/` (pure, empty so far) and `adapters/` (CLI + run manifest), a Makefile, a pinned multi-stage non-root Dockerfile, and GitHub Actions CI.
2. **Where:** `adapters/cli.py` (`python -m yuguard run` writes `out/manifest.json`), `adapters/manifest.py` (git SHA, uv.lock hash, Python, platform, CPUs), `tests/architecture/test_core_purity.py`.
3. **Why:** every later number must be traceable to a commit + lockfile + machine (manifest); the purity test enforces the "pure core, thin adapters" rule from the start; digests and Action SHAs were read live, never typed.
4. **Test:** `make ci` (lint, mypy --strict, pytest with a 90% coverage gate) and `make run` (cold no-cache build + offline run took 83 s locally with base images cached).
5. **Read first:** `tests/architecture/test_core_purity.py` (what "pure" means here), then `Makefile` (`run` target) and `Dockerfile`.

## Phase 1: normalizer + streaming PII shield (gate passed: CI run 47357309490 green on adb9a0e)
1. **Built:** sealed text types (`RawText` hides content, `RedactedText` only the shield can mint), Luhn/Verhoeff checksums, a spoken-number normalizer (Western + lakh/crore, digit-by-digit, double/triple, "oh", Unicode digits), and a streaming PII shield that emits redacted text as chunks arrive.
2. **Where:** `core/redaction.py`, `core/checksums.py`, `core/normalizer.py` (`parse_numbers`), `core/pii_shield.py` (`TurnShield.feed/finish`, `_RunRenderer._finish_chain` is the redaction decision), `core/types.py`.
3. **Why:** the shield only processes complete words and only looks backwards, so its output depends only on the turn's text, never on chunking (I7). Redaction is fail-closed: long digit chains are always redacted, checksums only pick the label, and a cue word (OTP/PIN/CVV) redacts short numbers too.
4. **Test:** `make test` runs 195 tests (98.8% coverage). Key ones: `tests/invariants/test_inv7_chunking.py`, `tests/invariants/test_inv1_no_raw_pii.py` (Hypothesis), `tests/adversarial/test_adversarial_pii.py` (split at every offset, full-width/Devanagari/zero-width digits).
5. **Read first:** the module docstring of `core/pii_shield.py`, then `_finish_chain`; then `docs/invariants.md` for exactly what I1/I7 claim and what they don't. Thresholds are in `tests/factories.py` until Phase 2 moves them into `policies/v1.yaml`.

## Phase 2: policy, intents, FSM, rules, audit chain
1. **Built:** `policies/v1.yaml` (every threshold, phrase list, severity, decision, source) with a strict validating parser; a lexicon intent tagger with clause-bounded negation (English before, Hinglish after, in-between for co-occurrences); a table-driven call FSM; 7 pluggable must-tier rules (R01-R04, R08, R09, R11); per-call SHA-256 audit chains; an in-order `CallSession` that ties them together.
2. **Where:** `src/yuguard/core/{policy,lexicon,intents,fsm,audit,session}.py`, `src/yuguard/core/rules/` (one module per rule, `registry.py` for `@register`), `policies/v1.yaml`.
3. **Why:** rules run only when a turn completes, on shielded text, so decisions are chunking-invariant (I7) and never see raw text; per-call chains are identical whatever the shard count; adding a rule is one class plus one YAML entry.
4. **Test:** `make test` (360 tests, 99% coverage). Key: `tests/invariants/test_inv4_hard_rules.py`, `test_inv5_escalation.py` (reference model in the test), whole-call I7; hand mutations (negation window 0, no in-span negation, closed hour window, R08 off-by-one) each make I4/I5 fail.
5. **Read first:** `policies/v1.yaml`, then `session.py` (`_complete_turn`), then `rules/escalation.py`, then the I4/I5 sections of `docs/invariants.md`.

## Phase 3: ordering/idempotency, shard engine, JSONL adapter, parallel runner (gate passed: CI run 47385908507 green on 301a92f)
1. **Built:** a per-call ordering buffer keyed on `(call_id, seq)` (duplicates dropped, out-of-order frames held back and applied in seq order, every irregularity an audited anomaly), a shard engine with blake2b routing, a JSONL reader that quarantines bad lines without echoing them, an append-only audit writer with a chain-heads manifest and `verify_log`, a spawn-based worker pool, and the CLI commands `yuguard audit --in F --workers N` and `yuguard verify-log`.
2. **Where:** `src/yuguard/core/{call,engine}.py`, `src/yuguard/adapters/{jsonl_io,audit_log,parallel,cli}.py`, `stream.max_pending_frames` in `policies/v1.yaml`.
3. **Why:** every piece of per-call state lives in one `CallProcessor`, so calls cannot see each other (I2) and arrival order or repeats cannot change a result (I3). Workers share nothing but the input file; per-call chains make `audit_heads.json` and `summaries.jsonl` byte-identical for any worker count.
4. **Test:** `make test` (425 tests, 99.7% coverage). Key: `tests/invariants/test_inv2_no_cross_call_leakage.py` (1000 calls, about 950 open at once, 1/2/4 shards in-process and 1/2/4 worker processes), `test_inv3_idempotent_ordering.py`, `tests/unit/test_call.py` (every anomaly path). Hand mutations (duplicate check off, arrival-order apply, shared seen table, shared open-turn table) each make I2 or I3 fail.
5. **Read first:** the module docstring of `core/call.py`, then `CallProcessor.accept`, then `adapters/parallel.py` (`run_shard`), then the I2/I3 sections of `docs/invariants.md`.

## Phase 4: simulator, evaluation, bench and profile, CLI pipeline, report (gate passed: CI run 47413115182 green on 1b4728c)
1. **Built:** a seeded call simulator with ground-truth labels from a policy-reading oracle (dev pack, and a held-out pack written after the lexicon freeze); per-rule precision/recall/F1 with call-level bootstrap intervals and errors grouped by template category; `yuguard run` (simulate, audit, verify, evaluate, HTML/JSON report), `bench` (100k calls, t-intervals, latency percentiles, RSS) and `profile`; two profile-driven optimizations.
2. **Where:** `src/yuguard/sim/` (`generator.py`, `stream.py`, `packs/*.yaml`), `src/yuguard/eval/`, `src/yuguard/adapters/{pipeline,bench,report,simulate,evaluate,cli}.py`; results in `docs/bench/`, method and numbers in `docs/EVAL.md` and `docs/PERF.md`.
3. **Why:** the held-out pack measures what the lexicon misses (first score: micro F1 34.7%, dev 100%), which is the case for the Phase 5 classifier; every reported number is a committed JSON with its SHA; optimizations were made only where the profile pointed (371 -> 487 calls/s on 100k calls, CPU per call 9.18 -> 6.91 ms). `make run` is sized for a cold run on a laptop (5 000 + 1 250 calls); `make eval` keeps 20 000 + 5 000.
4. **Test:** `make test` (574 tests, 99.4% coverage). Key: `tests/invariants/test_inv1_no_raw_pii.py` (end-to-end half: every output byte of a two-pack run, mutation `min_id_digits: 30` fails it), `test_inv8_determinism.py` (1/2/4 workers, repeat run, two hash seeds: byte-identical outputs), `tests/unit/test_perf_equivalence.py` (optimized functions equal the old code). The dev simulator found a real leak (PAN ending in letter O, fixed in `93cced8`).
5. **Read first:** `docs/EVAL.md` (protocol, freeze record, first held-out score), then `docs/PERF.md`, then `sim/generator.py` (`Oracle`, `make_call`), then `adapters/pipeline.py`.
