# Defense cheat sheet

**Why a state machine and rules, not an LLM judge?** Deterministic and replayable (same input,
policy and seed give the same verdict, I8), auditable (evidence span, rule id, source in YAML),
sub-millisecond per turn (`docs/PERF.md`), no network. The cost is recall on phrasings nobody
described: micro F1 55.3% for v3 on blind, 38.6% for v4 on blind2 (`docs/EVAL.md`). ADR 0001, 0005.

**A card number split across chunks?** The shield is a token transducer (`core/pii_shield.py`):
it emits only a safe prefix and holds back the trailing unfinished token and any open numeric run
(digits, number words, separators). The run is classified when it ends; a run over
`max_run_words` is redacted whole. Context cues look only backwards, so streaming is exact. I7
(Hypothesis, any split points) and I1 (end to end, every output byte scanned).

**Idempotency key? Missing, duplicate, late seq?** `(call_id, seq)` (`core/call.py`). A duplicate
is dropped (different content: anomaly); a frame ahead of a gap waits, applied in seq order; past
`max_pending_frames` the gap is skipped with SEQ_GAP, and a frame arriving later for a skipped seq
is a LATE_FRAME anomaly, not applied.
I3 shuffles and duplicates frames: same result.

**Why blake2b, not hash()?** `hash()` is salted per process, so a call could change shard between
runs or workers. **Why fail-closed redaction?** A missed digit run is a breach; an extra
redaction only costs a number in the log. **Why a Wilson bound in the breaker?** It trips only
when the violating-call rate is above the threshold with 95% confidence, so a few bad calls on a
small sample do not stop a healthy version (I6: 20 seeds, v14 always trips, v13 never).

**At 10x scale, what breaks first?** Not CPU: 6.91 ms CPU per call (`perf2-008fb0b3cd2d.json`)
is ~145 calls/s per core against ~12 calls/s average at 1M calls/day. First limits: every worker
reads the whole input to route it, one in-process breaker, one audit file. Remedy: Kafka
partitioned by call_id, checkpointed per-call state, per-partition breaker counts merged, a
columnar audit store.

**Live change: calling hours 09:00-18:00?** `policies/v4.yaml`, R01 `params: {start: "09:00",
end: "18:00"}`, a new policy version; the R01 boundary tests pin 08:00/19:00 and move with it.
**Add a rule?**
One class with `@register` in `core/rules/`, one YAML entry; the parser rejects unknown params.

**Classifier failure modes, calibration?** A measured, marginal component: on its own it finds
0.1% of blind and 6.0% of blind2 intents (ECE 0.030 / 0.028; `eval-v4-blind2-first-dc731273babc.json`)
against 97.5% on dev, where it was trained. It learns wording, not concepts. Never allowed to
clear an obligation (AI_LOG #28). Compiled to pure Python after profiling (30x).

**How do you know you did not overfit?** v1 frozen (sha256 pinned by a test) before held-out was
first scored; every later change in a new policy version, logged, re-scored; each of v3 and v4
scored on a pack written afterwards by an agent that never saw any policy (`docs/BLIND_PACK.md`).
Held-out became a development set once its misses were read, and the docs say so.

**Known, measured weak points?** (numbers: `docs/EVAL.md`) (a) R02 floods on unseen phrasing:
blind2 precision 13.0%, 10 602 false alarms. Fail-closed, but in production it means alert
fatigue. (b) The breaker counts flags, not truth, so detector drift trips a healthy version
(`v13`: 57 trips on held-out under v2, 56 on blind2 under v4). Remedy: count only critical rules
that fire on a detection (R03, R04, R09) and ignore low-confidence or unrecognised-phrasing flags
(R02, R08). (c) A concept lexicon plateaus at 63-69% recall on unseen text, because it matches only
the words its author listed and every fix covers phrasings already seen (v4: 61.7% on blind,
written after it; 38.6% on blind2). The fix is a semantic model trained on varied, real, labelled
transcripts with real ASR noise.

**Why ship at F1 ~39% out-of-sample?** 38.6% is v4's micro F1 on a pack written by an agent that
never saw the policy, and the loss is mostly precision in the fail-closed direction: recall is
68.5%, R01 and R11 are 100%, and every false alarm is an R02 or R08 flag for a phrase it did not
recognise. What does not depend on phrasing (calling hours, idempotency, ordering, determinism,
cross-call isolation, redaction of long identifiers) is tested as an invariant, not sampled.
Every weakness is measured per rule and per template category with call-level confidence
intervals, so an operator knows where the guard is weak instead of trusting the 100% dev score.
I would ship it as a deterministic, auditable floor (R02 and R08 in shadow mode), with a semantic
model trained on real transcripts as the next step, not as a replacement for human QA.

**Out of scope?** ASR errors, languages beyond English and Romanized Hinglish, adversaries who know
the lexicon, names and addresses as PII, unverified regulatory clause numbers.
