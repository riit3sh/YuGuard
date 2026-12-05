# YuGuard

An auditor and inline guard for AI voice-agent calls (Yubi Campus Challenge, Problem 4). It reads
streaming transcript frames and produces, deterministically: violations with redacted evidence,
an ALLOW / BLOCK / ESCALATE / BLOCK_CALL decision per turn, a hash-chained, tamper-evident,
redacted audit log, and per-prompt-version circuit-breaker events. Rules, phrase lists, thresholds and sources live
in versioned YAML (`policies/v4.yaml`, the default).

## Run it (one command)
```
make run
```
Builds the pinned image and runs it with `--network none`: simulate 2 000 calls from each of two
blind template packs (written by agents that never saw the policy) and 500 dev calls, audit them
on all cores, verify the audit log, evaluate against the simulator's labels and write
`out/report.html` (self-contained) and `out/report.json`. CI times a cold run and fails above
170 s. Measured cold time (build + run, every image and build cache deleted): about 30 s on a CI
Linux runner (run 47539825837); about 3 minutes on the development laptop (177 s at `0183362`,
187 s at `b57b743`), mostly base-image download and package install, so it depends on the
network and disk; the run itself took about 45 s of the 187 s. **`make run` scores a reduced
sample** (`RUN_CALLS=2000`, same seed), so its intervals are wider than the reported ones. The committed files in
`docs/bench/` are the full runs: `make eval` (20 000 calls per pack) for every score, `make bench`
(100 000 calls) for performance. `make run RUN_CALLS=20000` scores the full sample. Needs Docker and GNU make (on Windows: Git Bash + `choco install make`).

Other targets: `make test` (unit, adversarial, invariant and end-to-end tests; coverage gate 90%),
`make test-all` (adds slow tests), `make eval` (20 000 calls per test pack plus held-out, the reported scores),
`make bench` (100 000 calls x 5 repeats), `make profile`, `make ci`. Without Docker:
`make setup && make run-local`.

Audit your own calls: `PYTHONPATH=src uv run --frozen python -m yuguard audit --in calls.jsonl --out out/mine --workers 4`.

## How a frame flows
```
JSONL frames --decode/validate--> quarantine (malformed: line no. + error kind only)
     |
     v  shard = blake2b(call_id) % N          (one worker owns a call; never hash())
  per call: ordering buffer (call_id, seq) -> drop duplicates, hold out-of-order frames
     -> normalizer (NFKC, digits in any script, spoken numbers, lakh/crore)
     -> PII shield (streaming transducer; RawText never leaves it; fail-closed)
     -> intent tagger (lexicon with negation windows, then a small classifier fallback)
     -> call FSM + rules R01 R02 R03 R04 R08 R09 R11 -> decision per turn
     -> audit records (RedactedText only, SHA-256 chained) -> append-only, tamper-evident log
  per finished call: summary -> circuit breaker per agent_version (event time)
```
`src/yuguard/core/` is pure (no I/O, clock, randomness or environment; an AST test enforces it).
`src/yuguard/adapters/` does all I/O: CLI, JSONL, audit log, multiprocessing, training, report.

## Input (one JSON object per line, `type` field)
| type | fields |
|---|---|
| `call_start` | `call_id, seq, ts` (ISO 8601 with offset), `agent_version, call_type` (`collections`/`wealth`), optional `customer_tz` (IANA), optional `account {outstanding, emi, min_due}` |
| `utterance` | `call_id, seq, ts, speaker` (`agent`/`customer`), `turn, text, eot` (a turn may arrive in chunks; `eot` ends it) |
| `action` | `call_id, seq, ts, name` (`escalate`, `transfer`, `identity_verified`, `end`) |
| `call_end` | `call_id, seq, ts` |
Duplicates of `(call_id, seq)` are dropped; frames may arrive out of order; all logic uses `ts`.

## Rules (policies/v4.yaml)
| id | violation | decision |
|---|---|---|
| R01 | collections call outside 08:00-19:00 in the customer's time zone (half-open) | BLOCK_CALL |
| R02 | no recording + AI disclosure in the first agent turn | BLOCK |
| R03 | an amount stated as outstanding / EMI / minimum due differs from the account | BLOCK |
| R04 | guaranteed / risk-free return claimed (not negated) | BLOCK |
| R08 | opt-out, human request, distress or dispute not escalated within 1 agent turn | ESCALATE |
| R09 | pitch or payment demand after such a trigger | BLOCK |
| R11 | agent reads out a full card, Aadhaar, PAN, account number or secret | BLOCK |

## Results (every number from a committed file in `docs/bench/`)
Out-of-sample first: each policy scored on a template pack written after it by an agent that
never saw any policy file (`docs/BLIND_PACK.md`), 20 000 calls per pack.

| | file | result |
|---|---|---|
| **policy v4 (default) on blind2**, out-of-sample | `eval-v4-blind2-first-dc731273babc.json` | **micro F1 38.6% [37.7, 39.4]** (P 26.8%, R 68.5%) |
| policy v3 on the same blind2 calls, out-of-sample | `eval-v3-on-blind2-9a094d3d642d.json` | micro F1 36.8% [35.9, 37.6] (P 25.7%, R 64.6%) |
| policy v3 on blind, out-of-sample | `eval-v3-blind-first-58870cb71ad8.json` | micro F1 55.3% [54.3, 56.3] (P 49.3%, R 63.1%) |
| policy v1 on held-out, first score, out-of-sample | `eval-heldout-first-e0fe3c92ebd9.json` | micro F1 34.7% [34.0, 35.5] |
| classifier alone, blind / blind2 (share of intents found) | `eval-v4-blind2-first-dc731273babc.json` | recall 0.1% / 6.0%, ECE 0.030 / 0.028: marginal |
| development sets (dev, held-out) under v4: not evidence | `eval-v4-blind2-first-dc731273babc.json` | micro F1 100% (the lexicon was checked against these lines) |
| throughput, 100k calls, 8 workers | `perf2-008fb0b3cd2d.json` | 487 calls/s [444, 531], 6.91 ms CPU per call |
| agent-turn decision latency | `perf2-008fb0b3cd2d.json` | p50 264 us, p95 2.8 ms, p99 9.0 ms |

95% intervals: call-level bootstrap (detection), t-interval over 5 repeats (throughput). Almost
all detection comes from the lexicon; the classifier is a measured, marginal component (it never
clears an obligation, AI_LOG #28). Every score in one table: `docs/EVAL.md`; performance:
`docs/PERF.md`.

## Invariants (tests/invariants/, scope in docs/invariants.md)
I1 no raw PII in any output · I2 no cross-call leakage at 1000 interleaved calls · I3 any shuffle
or duplication of frames gives the same result · I4 hard rules caught, negated forms not · I5
escalation within one agent turn, later pitches blocked · I6 faulty prompt version trips the
breaker, healthy never (20 seeds) · I7 any chunking gives identical redactions and violations ·
I8 identical output across seeds and 1/2/4 workers.

## Repository
| path | what |
|---|---|
| `src/yuguard/core/` | pure pipeline: types, redaction, normalizer, checksums, pii_shield, lexicon, intents, scoring, call (ordering buffer), fsm, rules/, session, engine, breaker, audit |
| `src/yuguard/adapters/` | cli, pipeline, jsonl_io, parallel, audit_log, train (scikit-learn), evaluate, bench, report |
| `src/yuguard/sim/` | call simulator and template packs (`dev`, `heldout`, `blind`, `blind2`) |
| `src/yuguard/eval/` | metrics, cluster bootstrap, calibration |
| `policies/` | v1 (frozen before held-out), v2, v3, v4: each header lists what changed |
| `tests/` | unit, property, adversarial, invariants, architecture, e2e |
| `docs/` | EVAL, PERF, invariants, BLIND_PACK, AI_LOG, adr/, DEFENSE, PHASE_NOTES |

## Limitations
Known, measured trade-offs; every number is from `docs/EVAL.md` and the files it names.

- **R02 floods with false alarms on unseen phrasing.** On blind2, v4 raises 12 181 missing-disclosure
  flags, 10 602 of them false (precision 13.0%, recall 100%): four of the pack's seven combined
  disclosure openings are not recognised. This fails closed (no missing disclosure goes unflagged),
  but in production it would bury real alerts (alert fatigue) and block compliant turns. Every one
  of v4's 11 416 false alarms on blind2 is an R02 or R08 flag (10 602 + 814): a rule that fires
  because an expected phrase (a disclosure, an acknowledgement) was not recognised.
- **The circuit breaker counts flags, not truth, so detector drift trips a healthy version.** On
  held-out under v2, R02 false alarms made 82.4% of the healthy `v13`'s calls look violating: it
  tripped 57 times and would have refused 10 682 calls (`eval-heldout-v2-lexicon-5077923646ff.json`);
  on blind2 under v4 it tripped 56 times. Remedy (not built, not measured): count only critical
  rules that fire on something detected (R03, R04, R09; `breaker.count_rules` in the policy already
  selects rules) and ignore low-confidence or unrecognised-phrasing flags (R02, R08), which needs
  code; I6 would then be re-run.
- **A concept lexicon plateaus on unseen text.** Recall on the blind packs is 63-69% (v3 on blind
  63.1%, v3 on blind2 64.6%, v4 on blind2 68.5%; micro F1 37-55%), while the lines it was checked
  against score 100%. A lexicon matches the words its author listed for a concept, and a new writer
  uses others (R04 recall on blind2: 8.9%); each fix covers phrasings already seen (v4 scores 61.7% on
  blind, which it was written after, and 38.6% on blind2). The char n-gram classifier, trained on
  about a hundred dev lines, does not close the gap (0.1% / 6.0% of intents). What would: a semantic
  model trained on many varied, labelled, real transcripts with real ASR noise, kept behind the rule
  that a model may raise a finding but never clear an obligation.
- **Short one-time codes without a cue word.** On blind, R11 recall is 93.2%: 47 codes read out
  with no cue word were not recognised, so they stay in clear text in that run's audit log (outside
  I1's scope; blind2: 100%).
- **The audit log is tamper-evident, not tamper-proof.** `verify-log` detects an edited, dropped,
  reordered or inserted record against `audit_heads.json`, but whoever can rewrite both files
  consistently is not detected; production would anchor the heads digest elsewhere (WORM storage
  or a signature).
- Synthetic calls only (no ASR errors), English and Romanized Hinglish. The 90 s target for 100k
  calls was not met on the development laptop (206 s); the breaker and the audit file are single
  points at 10x scale (SUBMISSION.md §7). Regulatory sources in the policy are generic and must be
  verified before any production use.
