**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification (YuGuard)
**Candidate Name:** Ritesh S
**Institution & Roll Identifier:** VIT Vellore | 23BCT0248
**GitHub Repository Link:** https://github.com/riit3sh/Yubi_Task
**Target Commit Hash:** `b57b743` (last code commit)
Docs-only commits follow; final commit tagged `submission-final-3`.

## 1. Problem Definition
Audit every autonomous voice-agent call (100k/day, Indian lending: collections and wealth)
against policy, live and afterwards: catch violations with evidence, decide ALLOW/BLOCK/ESCALATE
per turn, never leak PII, and stop a bad prompt version early. The spec names no rules; I defined
seven, with sources (`policies/v4.yaml`).

## 2. Solution Approach with usecase
1. A dialer streams JSONL transcript frames to `yuguard audit`.
2. Each turn is redacted, intent-tagged and rule-checked; violating agent turns get BLOCK/ESCALATE.
3. Decisions go to a hash-chained, tamper-evident, redacted audit log (`verify-log`).
4. A circuit breaker refuses a prompt version whose violating-call rate is provably high.
5. `report.html`: per-rule precision/recall with CIs, examples, breaker events.

Trade-off: deterministic rules plus a small classifier, not an LLM judge: reproducible, auditable,
sub-millisecond, but blind to unseen phrasings (§6).

## 3. User Interface Design
CLI (`run`, `audit`, `simulate`, `bench`, `verify-log`) and a self-contained offline HTML report.

## 4. System Architecture & Technical Approach
A call is a finite-state machine over event-time-ordered frames: ordering/idempotency buffer
(key `(call_id, seq)`) → normaliser → streaming PII shield → intent tagger → FSM + rules →
decisions → audit records → breaker. `core/` is pure (no I/O, clock or randomness; AST-tested);
adapters do I/O and multiprocessing. Shards: `blake2b(call_id) % N`. The shield, a token
transducer, holds back unfinished numeric runs, so chunking cannot change redaction;
Luhn/Verhoeff only classify, never un-redact. Rules are registered classes; thresholds, lexicons
and sources are versioned YAML. Intents: lexicon (phrases, anchor/target pairs, negation
windows), then a TF-IDF char n-gram logistic-regression fallback compiled to pure Python (parity
1e-9). Breaker: Wilson 95% lower bound of the violating-call rate over each version's last 200 calls.

## 5. Invariants, Concurrency & Edge Conditions
Tested in `tests/invariants/`: I1 no raw PII in any output (canaries spoken, digit, separated,
chunk-split); I2 1000 interleaved calls equal isolated runs at 1/2/4 workers; I3 shuffled and
duplicated frames give the same result (Hypothesis); I4 hard rules caught, negated forms
("returns are not guaranteed") not; I5 a trigger needs escalation within one agent turn, later
pitches blocked; I6 the faulty version trips the breaker, the healthy never (20 seeds); I7 any
chunking gives identical redactions; I8 identical output across seeds and worker counts. Edge
cases: 07:59:59/19:00:00 in NRI time zones, Devanagari and full-width digits, zero-width
characters, conflicting duplicates, gaps, malformed JSON (quarantined). Scope:
`docs/invariants.md`. 879 tests (20 slow), coverage 99%.

## 6. Empirical Benchmarks & Performance Metrics
Detection, out-of-sample (micro F1, call-level bootstrap 95% CI, 20 000 calls per pack, each
**written after the policy by an agent that never saw one**, `docs/bench/eval-*.json`): **v4
(default) on blind2 38.6% [37.7, 39.4]** (P 26.8%, R 68.5%; R02 precision 13%: unseen
disclosures flagged); v3 on the same calls 36.8% [35.9, 37.6]; v3 on blind 55.3% [54.3, 56.3];
v1 on held-out (first score) 34.7% [34.0, 35.5]. Dev and held-out are development sets (v4:
100%), not evidence. Alone, the classifier finds 0.1% (blind) and 6.0% (blind2) of intents: marginal.
Throughput (100k calls, 8 workers, 5 repeats, 4-core laptop, `perf2-008fb0b3cd2d.json`, before
the classifier): 487 calls/s [444, 531], 6.91 ms CPU/call, agent-turn latency p50 264 µs, p99 8.97
ms. Compiling the classifier cut its cost 30x (1 746.6 → 58.2 s per 10k-call profile). Cold
`make run` (all caches deleted): ~30 s on CI's Linux runner, 177-187 s on a laptop (mostly
base-image download and package install).

## 7. Trade-Off Analysis & Scalability Limits
Lexicon rules are exact and explainable but generalise only by concept lists (blind
recall 63-69%); fail-closed choices (redact any long digit run, flag unknown phrasing) trade
precision for safety. At 10× (1M calls/day, ~12 calls/s average, peaks far higher) CPU is not the
limit (one core audits ~145 calls/s at 6.91 ms, before the classifier's ~29%); the in-process
breaker, the JSONL input every worker reads, and the append-only audit file are. Remedy: Kafka
partitioned by call_id, stateless workers with checkpointed state, per-partition breaker
counts merged, columnar audit store.

## 8. AI Assistance Audit Log
Claude Opus 5.5 (Claude Code) wrote most code under my review; 30 mistakes logged in
`docs/AI_LOG.md`. Example: it let the classifier add *obligation-clearing* intents, so a false
"AI disclosure" hid a missing one (fail-open); I4 caught it, and the parser now refuses such
intents. Another: a v3 phrase read "will there be extra charges" as a dispute (5 769 false
alarms); a test now checks every template line.
