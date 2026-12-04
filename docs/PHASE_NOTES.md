# Phase notes

A 5-line summary after each phase: what was built, where, why, how to test, what to read first.

## Phase 0: skeleton, pinning, Docker, CI (gate passed: CI run 47353356093 green on ef27f0c)
1. **Built:** a uv-locked Python 3.12 project (`pyproject.toml`, `uv.lock`), package `src/yuguard/` split into `core/` (pure, empty so far) and `adapters/` (CLI + run manifest), a Makefile, a pinned multi-stage non-root Dockerfile, and GitHub Actions CI.
2. **Where:** `adapters/cli.py` (`python -m yuguard run` writes `out/manifest.json`), `adapters/manifest.py` (git SHA, uv.lock hash, Python, platform, CPUs), `tests/architecture/test_core_purity.py`.
3. **Why:** every later number must be traceable to a commit + lockfile + machine (manifest); the purity test enforces the "pure core, thin adapters" rule from the start; digests and Action SHAs were read live, never typed.
4. **Test:** `make ci` (lint, mypy --strict, pytest with a 90% coverage gate) and `make run` (cold no-cache build + offline run took 83 s locally with base images cached).
5. **Read first:** `tests/architecture/test_core_purity.py` (what "pure" means here), then `Makefile` (`run` target) and `Dockerfile`.
