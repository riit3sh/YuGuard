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
