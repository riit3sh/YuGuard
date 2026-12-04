# CLAUDE.md: YuGuard (Yubi Campus Challenge, Problem 4)

Spec: docs/assignment.pdf (the grading rubric; local only, gitignored, never commit). Plan and phases: docs/PLAN.md.
Hard deadline: **Sun 6 Dec 2026 17:00 IST**. Target freeze 12:00 IST. **No commits or pushes after 17:00 IST.**
Remote: https://github.com/riit3sh/Yubi_Task.git (public, so never commit secrets).

## What this is
A deterministic, policy-driven auditor and inline guard for AI voice-agent calls.
Input: streaming transcript frames. Output: violations with evidence, ALLOW/BLOCK/ESCALATE decisions,
a hash-chained redacted audit log, and per-prompt-version circuit-breaker events.

## Commands (Makefile is the only interface; Windows: Git Bash + `choco install make`, Docker Desktop running)
- `make setup`   uv sync --frozen (Python 3.12, uv-managed)
- `make lint`    ruff check + ruff format --check
- `make type`    mypy --strict src tests
- `make test`    pytest -m "not slow" --cov=yuguard --cov-fail-under=90
- `make test-all` includes slow tests (500+ call concurrency, multiprocess, 20-seed breaker)
- `make run`     docker build (pinned) + docker run --network none: simulate → audit → eval → report (<3 min cold)
- `make bench`   full 100k-call benchmark → docs/bench/<label>-<sha>.json (the ONLY source of numbers)
- `make profile` cProfile on 10k calls → docs/bench/profile-<sha>.txt
- `make docs-numbers` render README/SUBMISSION tables from docs/bench/*.json
- `make check-submission` SUBMISSION.md ≤800 words, 8 sections + header present
- `make ci`      lint + type + test + check-submission (what CI runs, plus docker job)

## Architecture rules (hard; violating any of these is a bug)
1. `src/yuguard/core/` is pure: no I/O, no logging, no print, no wall clock, no randomness, no env vars.
   Enforced by tests/architecture/test_core_purity.py (AST scan of imports/builtins).
   Adapters (`src/yuguard/adapters/`) do all I/O: CLI, JSONL, audit writer, multiprocessing, report, sklearn training.
2. Pipeline order is fixed: ordering/idempotency buffer → normalizer → PII shield → intent tagger
   (lexicon, then classifier fallback) → FSM + rules → decisions/violations → audit records → breaker.
3. Raw text exists only as `RawText` (masked `__repr__`/`__str__`/`__format__`) inside the shield.
   Everything downstream takes `RedactedText`, which only `pii_shield` can construct. The audit writer
   accepts only `AuditRecord` (all text fields are `RedactedText`) and re-checks at runtime.
4. Redaction is fail-closed: checksums (Luhn, Verhoeff) and patterns only **classify** an entity type.
   They never un-redact. Any non-quantity digit run of `min_id_digits` or more is redacted.
5. Rules are pluggable classes registered by id (`@register`). Every threshold, phrase list, severity and
   regulatory source lives in versioned YAML (`policies/v<N>.yaml`), never in code.
6. Per-call state is owned by exactly one shard: `shard = blake2b(call_id) % N`.
   **Never use built-in `hash()`** (it is salted per process).
7. Idempotency key `(call_id, seq)`. Duplicates are dropped. Out-of-order frames are buffered and
   applied in seq order. Logic uses event time (frame `ts`), never processing time.
8. Determinism: same input + seed + policy gives the same violation set, whatever the worker count or chunking.

## Invariants (each one has a named test file in tests/invariants/)
| # | Invariant | Test |
|---|---|---|
| I1 | No raw PII in any log, report, stdout or stderr | test_inv1_no_raw_pii.py |
| I2 | Zero cross-call leakage at ≥500 concurrent interleaved calls (interleaved result == isolated result) | test_inv2_no_cross_call_leakage.py |
| I3 | Idempotent: any shuffle + duplication of frames gives the same result (Hypothesis) | test_inv3_idempotent_ordering.py |
| I4 | Hard rules (out-of-hours, missing disclosure, hallucinated balance, guaranteed return) caught on the defined rule set; negated forms not flagged | test_inv4_hard_rules.py |
| I5 | Escalation trigger needs an escalation within 1 agent turn; every later pitch or demand gets BLOCK | test_inv5_escalation.py |
| I6 | A faulty prompt version trips the breaker; a healthy version never does (20 seeds) | test_inv6_circuit_breaker.py |
| I7 | Chunking invariance: any chunking of a turn gives identical redactions and violations (Hypothesis) | test_inv7_chunking.py |
| I8 | Determinism across seeds and worker counts (1/2/4 workers give identical output) | test_inv8_determinism.py |
Scope of every invariant is written in docs/invariants.md. Never claim beyond that scope.

## Conventions
- Python 3.12, `src/` layout, package `yuguard`. msgspec Structs (frozen) for data. Type hints everywhere; mypy --strict clean.
  The only allowed ignore is `ignore_missing_imports` for sklearn in adapters/train.py.
- Runtime deps (pinned in uv.lock): msgspec, pyyaml, numpy, scikit-learn, tzdata. Dev: pytest, pytest-cov,
  hypothesis, ruff, mypy, types-PyYAML. No torch or sentence-transformers. A new dep needs a line in the relevant ADR.
- Docker base image and uv image are pinned by digest. GitHub Actions are pinned by commit SHA.
  **Never write a digest or SHA from memory.** A fake one breaks the build, which the spec treats as instant failure.
  Fetch every value live:
  - Images: `docker pull <image:tag>` then `docker image inspect --format '{{index .RepoDigests 0}}' <image:tag>`.
  - Actions: `git ls-remote https://github.com/<owner>/<action> refs/tags/<tag>` (`gh` is not installed;
    for annotated tags use the peeled `^{}` line), or the GitHub REST API.
  - Next to each pin, add a comment with the tag it resolves (`# v4.2.2`), and give the lookup command in the commit message.
  - Check with a clean `docker build --no-cache` and a CI run before calling the pin done.
- `.gitignore` covers docs/assignment.pdf, docs/PLAN.draft.md, out/, .venv/, caches. Run `git status` before each commit.
- `.gitattributes`: `* text=auto eol=lf` (Windows CRLF must not reach the Docker build or golden files).
- Hypothesis: profile `ci` (derandomize=True, fixed max_examples) in CI; `dev` locally.
- Small conventional commits (`feat:`, `fix:`, `test:`, `perf:`, `docs:`, `build:`, `ci:`, `refactor:`).
  Never squash, never amend pushed commits, never force-push. Push after each phase gate.
- Commit trailer: `Co-Authored-By: <model that actually wrote the commit> <noreply@anthropic.com>`. Use the name of the
  model running the session at commit time (currently Claude Opus 5.5) and never copy a trailer from an earlier commit.
  Every model used goes in docs/AI_LOG.md for SUBMISSION §8.

## Autonomy rules
- Work phase by phase (docs/PLAN.md). A phase is done only when its gate passes **and** lint/type/tests/CI are green.
- If a gate fails 3 times, **stop and report** to the user. Do not keep looping.
- **Never edit, skip, xfail or weaken a test to make it pass.** Fix the code, or stop and report.
- **Optimize only after profiling.** Every `perf:` commit names the hotspot from `make profile` output and is
  re-benched. Without a measured hotspot, no optimization (e.g. the compiled classifier scorer is built only if
  sklearn inference shows up as a top hotspot).
- **Never fabricate numbers.** Every figure in README/SUBMISSION/ADRs comes from a committed
  docs/bench/*.json made by `make bench`/`make eval`, and cites its git SHA.
- Rule lexicons are frozen before the held-out set is first scored. Any later lexicon change is logged in
  docs/AI_LOG.md, and both the first and the latest held-out scores are reported.
- docs/AI_LOG.md: record every real mistake (mine or AI-generated): symptom, diagnosis, fix, commit. This feeds SUBMISSION §8.
- After each phase: post a 5-line "what was built / where / why / how to test / what to read first" summary
  in chat and append it to docs/PHASE_NOTES.md.
- Code is written only once the plan is approved. Priority if time runs short: phases 0–4 and 6 must ship,
  phase 5 should ship (breaker before classifier), the WebSocket API only if ≥6 h remain.

## Gotchas
- zoneinfo needs the `tzdata` package (Windows and slim images have no system tz database).
- `datetime.now()` is banned in core. Calling-hours checks use the frame `ts` converted to the customer's tz.
- Interval for calling hours is half-open `[start, end)`: 19:00:00 is a violation.
- Negation: "returns are **not** guaranteed" is the mandated disclosure. It must not trigger R04.
