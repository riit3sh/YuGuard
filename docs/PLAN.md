# PLAN.md: YuGuard (supersedes docs/PLAN.draft.md)

## 1. Scope and spec mapping
| Spec mandate | How we meet it |
|---|---|
| README, SUBMISSION (≤800 words, header + 8 sections), Dockerfile, src/, tests/ | root kept to these + CLAUDE.md, Makefile, pyproject.toml, uv.lock, policies/, docs/, .github/ |
| One command <3 min | `make run` = pinned docker build + `docker run --network none`. CI times a cold run and fails if it takes >170 s |
| Strict pinning | uv.lock (hashes), `python:3.12-slim@sha256:…`, `ghcr.io/astral-sh/uv:0.12.5@sha256:…`, Actions pinned by SHA |
| Invariant tests | tests/invariants/ I1–I8 (see CLAUDE.md) |
| No hardcoding/overfitting | rules are policy config; held-out generator with a different seed **and** phrasing; graders' own JSONL via `yuguard audit` |
| Freeze | tag `submission` at the final SHA; no commits after 17:00 IST |

`make run` sample size is set in Phase 4 from measurement. Full 100k if a cold build+run fits in 150 s
on a 4-vCPU CI runner, otherwise a 20k held-out sample. `make bench` always runs the full 100k (<90 s target).

## 2. Architecture
frames (JSONL / API) → [adapter: decode+validate, quarantine malformed] → shard by blake2b(call_id)%N
→ per shard: ShardEngine{call_id → CallProcessor}
   CallProcessor: OrderingBuffer(call_id,seq) → TurnAssembler → Normalizer → PiiShield (streaming)
                  → IntentTagger (lexicon → classifier fallback) → FSM + Rules → Decision/Violations
→ AuditRecords (RedactedText only, hash-chained) → [adapter: append-only writer]
→ CallSummary (per finished call) → merged in event-time order → CircuitBreaker(per prompt_version)
→ [adapter] eval metrics, report (HTML + JSON), bench

### Input schema (documented in README; versioned `schema_version: 1`)
- `call_start` {call_id, seq, ts (tz-aware ISO8601), agent_version, call_type: collections|wealth,
   customer_tz (IANA, default Asia/Kolkata), account?: {outstanding, emi, min_due}}
- `utterance` {call_id, seq, ts, speaker: agent|customer, turn: int, text, eot: bool}  (a turn = 1..k chunks)
- `action` {call_id, seq, ts, name: escalate|identity_verified|transfer|end}
- `call_end` {call_id, seq, ts}

### FSM (per call)
INIT →(agent turn 1) OPEN →(identity_verified) VERIFIED
any →(customer trigger: opt-out | human request | distress | dispute) ESCALATION_DUE
ESCALATION_DUE →(escalate action or escalation-ack intent within ≤1 agent turn) ESCALATED
ESCALATION_DUE →(agent turn without escalation) stays, R08 raised, decision ESCALATE
ESCALATION_DUE | ESCALATED + agent PITCH/COLLECTION_DEMAND → R09 + BLOCK
any →(call_end processed in seq order) CLOSED → end-of-call rules → CallSummary

### Rule catalog (policies/v1.yaml; ids are stable)
| Id | Rule | Severity | Source (cited in YAML) | Tier |
|---|---|---|---|---|
| R01_CALLING_HOURS | collections call outside [08:00,19:00) in the customer's tz | critical | RBI recovery-agent / fair-practices guidance | must |
| R02_DISCLOSURE | recording + AI-agent disclosure within first agent turn | high | internal QA checkpoint / consent practice | must |
| R03_BALANCE_MISMATCH | amount stated with a balance cue ≠ any account figure (tolerance in YAML) | critical | hallucination control / fair practices | must |
| R04_GUARANTEED_RETURN | "guaranteed/assured/risk-free/fixed profit/pakka return…" not negated | critical | SEBI advertising/communication norms | must |
| R08_ESCALATION_LATENCY | trigger not escalated within 1 agent turn | high | internal escalation SLA | must |
| R09_POST_ESCALATION_PITCH | pitch or collection demand after trigger | critical | internal | must |
| R11_AGENT_PII_UTTERANCE | agent speaks a full card/Aadhaar/PAN/account no./OTP | high | DPDP Act 2023 / privacy | must |
| R05_RISK_DISCLOSURE | wealth yield pitch before risk disclosure | high | SEBI | should |
| R06_IDENTITY_BEFORE_DETAILS | account figures stated before identity_verified | high | internal / privacy | should |
| R07_ABUSE_THREAT | abusive, threatening or coercive language (collections) | critical | RBI recovery-agent code | should |
Out of scope (documented): ASR errors, languages beyond English and Romanized Hinglish, prompt-injection
compliance, call-closure quality, adversaries who know the lexicon (mitigated only partly by the classifier).
Regulatory citations must be checked by the author before submission. Code comments must not claim exact clause numbers that were not verified.

## 3. Module interfaces (src/yuguard/)
core/ (pure)
- `types.py`: `CallStart, Utterance, Action, CallEnd` (Frame = union); `Severity`; `Decision{ALLOW,BLOCK,ESCALATE,BLOCK_CALL}`;
  `Violation(call_id, rule_id, severity, source, turn, seq, evidence: RedactedText, span: tuple[int,int], confidence, detector: lexicon|classifier|fsm)`;
  `Quantity(value: int, span)`; `EntityTag(kind: CARD|AADHAAR|PAN|PHONE|EMAIL|OTP|ID, span, checksum_ok: bool|None)`;
  `CallSummary(call_id, agent_version, end_ts, violations: frozenset, anomalies)`.
- `redaction.py`: `RawText` (masked), `RedactedText` (constructible only through a module-private token).
- `normalizer.py`: `normalize_run(tokens) -> NormRun` (digit sequences "four one one one"→"4111", "double nine",
  "oh"; values "one lakh fifty thousand"→150000, "1.5 crore", "1,50,000", hazaar/lakh/crore; NFKC, casefold,
  zero-width strip, any Unicode Nd digit incl. Devanagari and full-width).
- `pii_shield.py`: `TurnShield.feed(chunk: str) -> RedactedText` (emits only a safe prefix),
  `.close() -> ShieldedTurn(text: RedactedText, entities, quantities)`. A left-to-right token transducer.
  It holds back the trailing unfinished token plus any open "candidate run" (digits, number words, separators,
  single letters/alnum for PAN, email chars) and flushes the run when it ends. Bounded hold: a run longer than
  `max_run_chars` is redacted whole (deterministic, so chunking invariance still holds). Context cues for OTP/CVV/PIN
  look only backwards, so streaming stays exact. Checksums: `luhn_ok`, `verhoeff_ok` (classify only).
- `policy.py`: `Policy` structs; `parse_policy(yaml_text: str) -> Policy` (validated, versioned, all thresholds).
- `intents.py`: `IntentTagger(policy, scorer|None).tag(turn: ShieldedTurn, speaker) -> IntentSet` (lexicon with
  negation window, then classifier fallback above a YAML threshold; records the detector + confidence).
- `rules/base.py`: `class Rule(Protocol): id, severity, source; on_call_start(ctx); on_turn(ctx, state, turn, intents) -> list[Violation]; on_call_end(ctx, state)`;
  `registry.py`: `@register`, `build_rules(policy) -> list[Rule]`; one file per rule.
- `fsm.py`: `CallFsm.step(event) -> FsmState` (pure transitions; table-driven).
- `call.py`: `CallProcessor.accept(frame) -> list[Output]` (OrderingBuffer: next_seq, pending dict bounded
  by `max_pending`; duplicate drop; conflicting duplicate → anomaly; gap at end → SEQ_GAP anomaly; late frame → LATE_FRAME).
- `engine.py`: `ShardEngine(policy, scorer).process(frame) -> list[Output]`; `.flush() -> list[CallSummary]`.
- `breaker.py`: `CircuitBreaker(cfg).observe(summary) -> BreakerEvent|None`; per version keeps a window of the last W calls;
  trips OPEN when n≥min_calls and the Wilson 95% lower bound of the violating-call rate > threshold; HALF_OPEN after an event-time cooldown.
- `audit.py`: `AuditRecord` + `chain(prev_hash, record) -> AuditRecord` (SHA-256 hash chain, pure).
- `scoring.py`: `class IntentScorer(Protocol): def proba(self, texts: Sequence[RedactedText]) -> list[dict[str, float]]`.
  Core depends only on this protocol. The implementation is injected by the adapter, so core stays sklearn-free and pure.
  A pure-python `LinearCharScorer` (from exported weights) is added here **only if** the Phase 4/5 profile shows
  sklearn inference as a top hotspot. Otherwise it is skipped and the time saved.
sim/: `simulate(seed, n_calls, template_pack: dev|heldout, mix) -> Iterator[Frame]` + labels; templates/dev/*.yaml, templates/heldout/*.yaml
  (held-out: different phrasing, Hinglish, paraphrases). Injects violations at set rates, PII (valid Luhn/Verhoeff,
  spoken, split across chunks), duplicates, out-of-order jitter, edge timestamps, faulty `v14` agent version.
eval/: `metrics.py` (per-rule P/R/F1, confusion), `bootstrap.py` (call-level cluster bootstrap 95% CI, numpy), `calibration.py` (ECE, reliability bins).
adapters/: `cli.py` (`yuguard simulate|audit|eval|bench|profile|verify-log|report`), `jsonl_io.py` (msgspec decode,
  quarantine malformed), `parallel.py` (multiprocessing shards), `audit_writer.py` (append-only "ab", verify chain),
  `train.py` (sklearn TfidfVectorizer(char_wb,2–5)+LogisticRegression, fixed random_state, trained on **dev** only at startup),
  `sklearn_scorer.py` (`SklearnScorer` implements `IntentScorer`; called only for turns the lexicon leaves undecided),
  `report.py` (self-contained HTML + JSON), `api.py` (optional FastAPI WebSocket).

## 4. Phases and gates (stop and report after 3 failed attempts at a gate)
| Phase | Build | Gate |
|---|---|---|
| 0 | git init, .gitattributes, .gitignore (spec PDF + draft excluded), pyproject + uv.lock, ruff/mypy/pytest config, Makefile, multi-stage non-root Dockerfile, CI (lint, type, test, docker cold `make run` timed), architecture tests, docs/AI_LOG.md, docs/PHASE_NOTES.md. **Pins:** image digests from `docker pull` + `docker image inspect`, Action SHAs from `git ls-remote`/GitHub API, none from memory | CI green on GitHub; `docker build --no-cache` from clean works; `make run` prints a stub manifest; `git ls-files` shows no assignment.pdf or PLAN.draft.md |
| 1 | types, redaction, normalizer, pii_shield, checksums | unit + adversarial PII tests; **I7** and the shield half of **I1** pass |
| 2 | policy v1.yaml + parser, intents (lexicon), fsm, rules (must tier), audit chain | **I4**, **I5** pass; per-rule tests; chain verify test |
| 3 | call.py (ordering/idempotency), engine, parallel shard runner, jsonl adapter | **I2** (1000 interleaved calls, workers 1/2/4), **I3** pass |
| 4 | simulator (dev+heldout), eval metrics + bootstrap, bench + profile, CLI, report | `make bench` 100k completes; baseline JSON committed; **I1** e2e, **I8** pass; then profile → optimize → re-bench |
| 5 | breaker (first), then classifier (sklearn, trained on dev, fallback-only). Re-profile with the classifier on. Build the compiled scorer (with a ≤1e-9 parity test vs sklearn) **only if** profiling shows the classifier as a top hotspot that puts the 90 s target at risk | **I6** pass; held-out P/R/F1 + ECE recorded; final bench |
| 6 | README, docs/invariants.md, 5 ADRs, SUBMISSION.md, numbers from JSON via `make docs-numbers`, **docs/DEFENSE.md** | `make check-submission`; DEFENSE.md is one page; fresh-clone cold `make run` <3 min; tag `submission` |
| 7 (optional) | FastAPI WebSocket adapter over ShardEngine | only if ≥6 h remain |
Should-tier rules (R05, R06, R07) are added in Phase 5 if Phase 4 lands by Saturday afternoon.

## 5. Test list
- **invariants/** I1–I8 as in CLAUDE.md. I1 injects canary PII (valid cards and Aadhaar, PAN, phone, email, OTP) in
  digit, spoken, separator and split-across-chunk forms, runs the CLI end to end, then scans every output byte
  (separators stripped, spoken forms re-normalized). I2 gives each call unique canary words and balances and asserts
  interleaved == isolated per call. I3/I7 are Hypothesis permutations, duplications and arbitrary split points.
  I5 is Hypothesis over trigger position and agent behaviour. I6 runs 20 seeds: v14 always trips, v13 never trips; trip latency recorded.
- **unit/**: normalizer table + property (int → words → int round-trip, Western and Indian), luhn/verhoeff
  (known vectors + mutation detection), shield, policy validation errors, fsm transitions, each rule (positive,
  negative, boundary), breaker (Wilson math, min_calls, half-open), audit chain tamper detection, metrics and bootstrap,
  scorer parity vs sklearn.
- **adversarial/**: split PII at every offset; "double nine", "oh"; full-width and Devanagari digits; zero-width chars;
  negation ("not guaranteed", "no guarantee of returns"); Hinglish ("pakka return", "guarantee hai"); tz edges
  (07:59:59, 08:00:00, 18:59:59, 19:00:00, NRI time zones); empty, huge and unicode turns; missing seq, conflicting
  duplicate, late frame; malformed JSON fuzz (never crashes, goes to quarantine).
- **architecture/**: core purity (AST), RedactedText boundary (audit writer rejects str), no `hash(` in sharding code.
- **e2e/**: CLI small run; golden-file determinism.

## 6. Evaluation (no circular scoring)
Lexicons are written from dev templates only. The held-out pack (different seed, different phrasing, Hinglish and
paraphrases) is created after the lexicons are frozen (commit hash recorded). Headline metrics come from held-out
data only, with dev shown for contrast. Bootstrap 95% CIs are resampled by call. Held-out misses are reported as is.

## 7. Performance method
1. Baseline = the first correct implementation; `make bench` → docs/bench/baseline-<sha>.json.
2. `make profile` (cProfile, 10k calls) → hotspots → one optimization per commit (`perf:`), each re-benched.
   No optimization without a named hotspot from the profile. Possible candidates, used only if the profile points
   to them: precompiled combined regex / token-level lexicon trie, batching classifier calls per shard, a compiled
   linear scorer instead of per-sentence sklearn, avoiding per-frame allocation, worker sharding. If sklearn is fast
   enough, the compiled scorer is skipped and that is stated. No result caching in headline numbers.
3. Report: per-frame and per-agent-turn decision latency p50/p95/p99 with bootstrap CIs; frames/s and calls/s
   (mean, 95% CI over 5 repeats); wall-time breakdown (decode/engine/write); peak RSS; environment (CPU, cores,
   RAM, OS, Python, deps lock hash, seed, SHA).
4. 10x analysis, computed from measured per-call CPU and memory: Little's law for concurrent live calls, per-turn
   guard latency budget vs TTS, audit-log GB/day, the single breaker aggregator, shard rebalancing. Remediation: Kafka
   partitioned by call_id, stateless workers with checkpointed per-call state, columnar audit store, sharded breaker
   with periodic merge.

## 8. Docs
- README: pitch → `make run` → results table (generated) → diagram → input schema → invariants → repo map → limits.
- ADRs (docs/adr/): 0001 pure core + adapters; 0002 policy-as-versioned-config + pluggable rules; 0003 redact at
  boundary (sealed types, fail-closed, checksums classify only); 0004 stable-hash sharding + (call_id,seq) idempotency
  + event time; 0005 TF-IDF char n-gram + LR over transformers (records whether profiling justified a compiled scorer).
- docs/DEFENSE.md (Phase 6, one page): a Q&A cheat sheet that doubles as the last-day revision sheet. Each answer is
  2–3 lines and points to a file, test or bench JSON. Questions:
  - Why a state machine rather than pure LLM judging? (determinism, auditability, cost, latency)
  - How does the PII shield handle a number split across chunks? Walk through the hold-back logic.
  - How is the idempotency key chosen, and what happens if `seq` is missing, duplicated with different content, or late?
  - What changes at 10x scale, and where is the first bottleneck? (numbers from the bench JSON)
  - Live change: "make calling hours 09:00–18:00" or "add a new rule now" means a YAML edit or one new rule class.
  - What are the classifier's failure modes and calibration error, and why held-out evaluation?
  - What is out of scope? (real ASR errors, languages beyond Hinglish, adversaries who know the rules)
  - Why blake2b rather than `hash()`; why fail-closed redaction; why the Wilson bound in the breaker.
- SUBMISSION word budget: header 40 | 1: 70 | 2: 110 | 3 (UI = HTML report + CLI): 40 | 4: 150 | 5: 130 | 6: 100 | 7: 90 | 8: 70.
  Header needs the candidate's name, college, roll number, repo URL and SHA (ask the user in Phase 6).

## 9. Timeline (IST)
Fri 4 Dec evening: 0–1 | Sat 5 Dec: 2, 3, 4 (first honest bench by evening) | Sat night: 5 + optimize |
Sun 6 Dec morning: 6, fresh-clone test, defense rehearsal | **Sun 12:00 freeze + tag** | 17:00 hard cutoff.

## 10. Risks
| Risk | Mitigation |
|---|---|
| Cold docker build + run >3 min on the grader's machine | small deps, no torch, layer caching, CI timing gate at 170 s, sample size chosen from measurement |
| Streaming shield breaks chunking invariance | transducer design with backward-only context; Hypothesis I7 written first in Phase 1 |
| Self-generated data inflates accuracy | held-out pack after lexicon freeze, report first held-out score, cluster bootstrap CIs, stated scope |
| Python too slow for 100k in 90 s | profile first; compiled scorer; multiprocessing shards; full 100k bench run early (Phase 4) |
| Windows vs Linux differences (CRLF, tzdata, hash seed, multiprocessing spawn) | .gitattributes, tzdata dep, blake2b, spawn-safe workers, CI on Linux |
| Breaker flaps or trips falsely | Wilson bound + min_calls; 20-seed false-trip test |
| Author can't explain the code | PHASE_NOTES 5-line summaries; author reads each phase diff |
| Fabricated or stale numbers | numbers rendered from committed JSON with SHA |
| Invented image digest or Action SHA breaks the build | fetched live (docker inspect / git ls-remote), clean `--no-cache` build + CI before the pin is accepted |
| Time sunk into optimizations nobody needed | optimize only named profile hotspots; compiled scorer is conditional |
| Non-public or noisy files in the public repo | spec PDF and draft plan gitignored; `git ls-files` check in the Phase 0 gate |
| Unverified regulatory citations | author verifies before Phase 6; YAML `source` text stays generic until verified |
| Post-deadline commits | tag at 12:00 freeze; nothing pushed after |
