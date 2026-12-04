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
