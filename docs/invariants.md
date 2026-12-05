# Invariants and their scope

Each invariant has a named test in `tests/invariants/`. This file states exactly what is
claimed, and what is not. Sections are added as each phase lands.

## I1: no raw PII in outputs
**Shield half (Phase 1):** `test_inv1_no_raw_pii.py`. For PII embedded in random sentences and
split into random chunks, neither any streamed emission nor the final redacted text contains
the PII value (compared on digits only, so separators or spacing cannot hide a leak).

In scope:
- cards (13-19 digits, Luhn-valid), Aadhaar (12 digits, Verhoeff-valid), Indian mobiles
  (with or without +91 / 91 / 0), account-style numbers (9-18 digits), PAN, emails and UPI handles;
- short secrets (3+ digits) within `secret_cue_window` words after a cue (OTP, PIN, CVV, password,
  and, from policy v2, "code");
- renderings: plain, grouped with any of ` - . , /`, digit-by-digit speech, "double/triple",
  "oh" for zero, pair speech ("forty one eleven"), mixed digits and words, full-width and
  Devanagari digits, zero-width and no-break characters inside numbers.

Guarantee mechanism: redaction is fail-closed. Any chain of number groups with
>= `min_id_digits` digits is redacted; checksums only choose the label.

Not in scope: PII interrupted by unrelated words ("4111 umm 1111 ..."), emails spoken as
"john dot doe at gmail", numbers in non-English number words other than lakh/crore/hazaar,
names and addresses. Identifier fields (`call_id`, `agent_version`) are written as given: they
must be opaque ids, not phone or account numbers.

Quarantined input lines (Phase 3) keep only the line number, an error category and the schema
path (`$.speaker`), never the line or msgspec's error message, because those messages quote
input values (`Invalid enum value '4111111111111111'`).

**End-to-end half (Phase 4):** `test_end_to_end_no_pii_in_any_output`. The whole `yuguard run`
pipeline runs in a subprocess (300 simulated dev calls, 2 workers). Every file it writes except
the simulated input `dev/input/frames.jsonl` (labels, audit shards, heads, summaries, quarantine,
eval, report JSON and HTML, manifest, timings), its stdout and its stderr are scanned for every
card, Aadhaar, phone, account number, PAN and email the simulator injected. The scan undoes the
renderings: spoken digits ("double nine", "oh") become digits, separators between digits are
dropped, and letter O and digit 0 compare equal for PANs. Not vacuous: the same scanner must find
at least 95% of the injected values in the input's turn texts. Mutation check: setting
`min_id_digits` to 30 makes the test fail on an audit shard file. Short secrets (4-6 digit OTPs)
are left to the shield half, because a file-wide scan cannot tell them from timestamps.

The PAN shape the simulator produces exposed a real leak in Phase 4: a PAN ending in the letter O
("ABCDE1234O") was read as a spoken zero and kept as "abcde 12340". Fixed in `93cced8`; the
shield-half PAN test now folds O/0 and failed before the fix.

Gap found by the first held-out evaluation (docs/EVAL.md): a short code read out with none of
v1's cue words ("please read back the code, it's 4829") was not redacted, so it stayed in the
audit log. Policy v2 adds "code" to the cue words (a post-freeze change, AI_LOG #24); the shield
and R11 tables cover that line. A short secret with no cue word at all ("it's 4829") is still out
of scope: without context, 4829 cannot be told from an amount.

## I2: zero cross-call leakage
`test_inv2_no_cross_call_leakage.py`. 1000 random calls (`tests/callgen.py`: every must-tier
rule, negated forms, escalation triggers, PII, amounts, random chunking; each call has its own
account figures and a unique canary word) are run one at a time ("isolated"), then interleaved at
random (each call's own frames in order) and run through 1, 2 and 4 shard engines in one process,
and through the real worker pool (`yuguard audit --workers 1|2|4`, separate processes). Asserted:
every call's decisions, audit records and summary equal its isolated result; per-call chain heads
equal the isolated ones (worker pool: `audit_heads.json` digest and `summaries.jsonl` bytes); at
least 500 calls were open at the same time (measured by the engines: 959, 943 and 952 for
1, 2 and 4 shards with the test's seed);
no call's audit text or evidence contains another call's canary.

Why it holds: all per-call state (ordering buffer, open-turn shields, FSM, audit chain) lives in
that call's `CallProcessor`; the only shared object is the immutable `Pipeline` (policy, lexicon
matchers, rule instances, which keep no per-call state). Mutation check (by hand, Phase 3):
sharing the seen-seq table or the open-turn table between calls makes this test fail.

Scope: the generated call mix above, in one process or across worker processes on one machine.
Not claimed: leakage through the host (memory corruption, a shared output directory written by
two runs at once).

## I3: idempotent under any shuffle and duplication
`test_inv3_idempotent_ordering.py`. Hypothesis builds 1-3 random calls, adds any number of
duplicates of any frames (equal copies), shuffles the whole stream, and runs it with 1 or 2
shards. Asserted per call: decisions, audit records and summary equal those of the in-order
stream; each duplicate is counted and dropped; no anomaly is reported. A fixed test reverses a
whole call and doubles every frame (call_end first, call_start last).

Why it holds: the idempotency key is `(call_id, seq)`. Frames are held back until every lower seq
has arrived and are applied in seq order; the session decides only on applied frames, and event
time (`ts`) comes from the frames, never from arrival. An exact duplicate of a seen or held-back
seq is dropped. Mutation check: disabling duplicate detection, or applying frames in arrival
order, makes this test fail.

Scope and limits (each is an audited anomaly, tested in `tests/unit/test_call.py`, not part of
the invariant):
- held-back frames per call are bounded by `stream.max_pending_frames` (policy: 256). Past it, the
  gap is skipped (`SEQ_GAP`) and a frame arriving later for a skipped seq is `LATE_FRAME`, not
  applied. Reorderings within the bound are covered by I3; beyond it, results depend on arrival.
- a different frame with an already-seen seq is `CONFLICTING_DUPLICATE`; the first one is kept
  (an inline guard cannot take back a decision). Which frame arrives first depends on arrival.
  After a call has closed its frames are no longer kept, so a conflicting duplicate arriving then
  is dropped like an exact one.
- frames below the call_start's seq are `SEQ_BEFORE_START`; above the call_end's, `FRAME_AFTER_END`;
  a second call_start is `EXTRA_CALL_START`; a call_id whose call_start never arrives is audited
  once as `MISSING_CALL_START` and has no summary; a call without call_end is closed at end of
  input (`CALL_WITHOUT_END`, using the last applied frame's seq and ts).
- closed calls keep a small tombstone (chain head and seq bookkeeping) so late duplicates are still
  dropped; tombstones are kept for the whole run (bounded by the input, not evicted).

## I7: chunking invariance
`test_inv7_chunking.py`. For any text and any split into chunks (including mid-word and
mid-number), the shield's final output (redacted text, entity tags, quantities) equals the
output for the unsplit text, and the streamed emissions joined by spaces equal the final text.

Why it holds: the shield only ever processes complete words (a word is complete once
whitespace follows it or the turn closes; over-long words are cut at fixed offsets), and its
left-to-right fold reads context only backwards. Its output is therefore a function of the
word sequence, which depends only on the concatenated text.

Tested on: a transcript vocabulary mixing numbers, PII, Hinglish, unicode tricks and varied
whitespace; arbitrary unicode text; PII in all renderings above; one character per chunk.

**Whole calls (Phase 2):** `test_call_violations_any_chunking`. Random calls (both speakers,
words that trigger every must-tier rule and their negations, PII, amounts) give the same
decisions, violations (rule, evidence, span, detail), audited text and FSM outcome whether each
turn arrives whole or split at arbitrary offsets. Frame seq numbers are excluded from the
comparison because more chunks consume more seq numbers. Why it holds: rules run only when a
turn completes, on the shield's final output, which is chunking-invariant (above).

## I4: hard rules are caught; negated forms are not
`test_inv4_hard_rules.py`. Hypothesis builds whole calls from four independent parts, each with
an oracle written in the test:

| Rule | Generated | Flag expected iff |
|---|---|---|
| R01 calling hours | 6 time zones + default, local wall-clock time with boundary seconds weighted, both call types | collections call and local time outside `[start, end)` from the policy |
| R02 disclosure | recording and AI disclosure, each present / absent / negated | either one is not present |
| R03 balance | account figure stated exactly, within tolerance, or off by more than 2x tolerance; as digits, Western or Indian grouping, ₹/rs/rupees, spoken Western or Indian words | collections call and the amount is off |
| R04 guaranteed return | 6 claim forms, 5 negated disclosures (English before, Hinglish after, negator between) and neutral text | a claim |

Every agent turn is also split into random chunks. Boundary times (07:59:59, 08:00:00,
18:59:59, 19:00:00 IST) are tested exactly in a separate test.

Scope: the phrasings in the test are the defined rule set. Paraphrases outside the lexicon are
measured by the held-out evaluation (Phase 4/5) and not claimed here. R01 checks the call's
start time only. R03 needs account figures in `call_start`; it checks the amount against the
figure named by the nearest cue (or every figure if that one is missing), within
`max(tolerance_abs, tolerance_rel x figure)`. Dates on which a time zone changes DST are not
generated. Mutation check (done by hand, Phase 2): setting the negation window to 0, dropping
in-span negation, and making the window closed `[start, end]` each make this test fail.

Since Phase 5 the property test runs twice: lexicon only, and with the classifier fallback the
guard uses (trained on dev, the default policy's intents). Both must match the oracle. The
first run of the second variant failed: the classifier read "i am calling from the lender" as an
AI disclosure and so hid a missing one (R02). Intents that clear an obligation (the disclosures,
the escalation acknowledgement) are now lexicon-only, and the policy parser refuses them in the
classifier section (AI_LOG #28). With the classifier, the claim still covers only the test's
phrasings: on other text the classifier can add a guarantee claim or a pitch the lexicon did not
see, including in a negated sentence, which errs towards a flag. That rate is measured on the
held-out pack, not claimed here.

## I5: escalation within one agent turn; pitching blocked afterwards
`test_inv5_escalation.py`. Hypothesis generates calls as sequences of customer turns (triggers:
opt-out, human request, distress, dispute; negated triggers; neutral), agent turns (neutral,
acknowledgement, negated acknowledgement, pitch, demand, negated demand, acknowledgement plus
pitch) and escalate/transfer actions, each turn split into random chunks. A reference model
written in the test (not the code's FSM) predicts, per agent turn, whether R08 and R09 must
fire. Checked for every agent turn: R08 iff predicted, R09 iff predicted, and every predicted
R09 comes with a decision that blocks speech (BLOCK, or ESCALATE when R08 fires too).

Semantics: after the first trigger, the agent turn that uses up `max_agent_turns` (policy: 1)
without an escalation acknowledgement or a preceding escalate/transfer action fires R08, at most
once per trigger. Once a trigger has happened (or the agent escalated on its own), every
pitch or payment demand fires R09. A call that ends before the agent speaks again is not
flagged. Scope: the trigger and behaviour phrasings in the test; the allowance is read from the
policy. Mutation check: an off-by-one in R08 makes this test fail. Since Phase 5 the property
test also runs with the classifier fallback (as for I4); the escalation acknowledgement is
lexicon-only, so a classifier error can add a trigger or a pitch (a flag), never satisfy R08.

## I6: a faulty prompt version trips the breaker; a healthy one never does
`test_inv6_circuit_breaker.py`, with the breaker configuration of the default policy
(`policies/v4.yaml`, unchanged since v2: Wilson lower bound of the violating-call rate over a version's last 200
calls above 30%, at least 100 calls; 15 minutes of event time open, then half-open). The dev pack
makes 85% of calls with the healthy version `v13` and 15% with `v14`, whose agent-fault rates are
three times higher. Labelled violating-call rates are 18.0% and 45.7% (20 000 calls); R01 is not
counted (calling hours are the dialer's fault, not the prompt's).

- 20 seeds x 2 000 calls, each call's outcome taken from the simulator's labels (a perfect
  detector), fed in event-time order. Asserted per seed: `v14` trips at least once and never
  before `min_calls` of its calls; `v13` never trips and no `v13` call is refused.
- The same property with the guard's own findings: simulate, `audit` with 2 worker processes,
  breaker over `summaries.jsonl`. One seed in the fast suite, all 20 in the slow one.

Measured with the test's seeds (`pytest -s` prints them): `v14` first tripped after 100 of its
calls in 18 seeds, after 104 and 182 in the other two; every seed tripped two or three times,
since a half-open breaker re-opens on the next 100 calls. Through the real pipeline (slow test,
all 20 seeds) every seed gave exactly the counts its labels give (calls, violating calls, trips,
refused calls): on dev phrasing the guard flagged the same violating calls the labels name.
That slow run was first measured with policy v2 before the classifier, and repeated at the
freeze with policy v4 and the classifier (`make test-all` at `c0ae73c`, code as `9a094d3`: 879
passed): all 20 seeds pass. On the blind pack, v3's false alarms tripped the healthy version 4
times in 20 000 calls (`eval-v3-blind-first-58870cb71ad8.json`); on blind2, v4's tripped it 56
times (`eval-v4-blind2-first-dc731273babc.json`; README, Limitations).
Mutation check: a threshold of 0.15 fails the test on seed 1 (the healthy version trips), 0.55
fails it too (the faulty version never trips).

Scope: the simulator's two versions and their fault rates, with dev phrasing (where the guard's
findings match the labels). The breaker counts what the guard *flags*: when the detector raises
false alarms on unfamiliar phrasing, those count too. On the held-out pack this can push a
healthy version over the threshold (`make run` shows it per version, next to the labelled rate).
That errs on the side of stopping a version. The trip threshold was set from the dev
simulator's rates, so this is a test of the mechanism on a known gap (18% vs 46%), not of how
small a degradation it can detect.

## I8: determinism across worker counts, runs and hash seeds
`test_inv8_determinism.py`. The `yuguard run` pipeline (150 simulated calls, seeds 1 and 2) is run
with 1, 2 and 4 workers and once more with 1 worker; then in subprocesses with `PYTHONHASHSEED` 0
and 12345 against an in-process run. Byte-identical in every case: the simulated input and labels,
`summaries.jsonl`, `quarantine.jsonl`, `audit_heads.json` (which fingerprints every per-call audit
chain), the circuit breaker's `breaker_events.jsonl` and `breaker.json` (computed after the merge,
in `(end_ts, call_id)` order), `eval.json` and `report.json`. Different seeds give different data
(sanity check). 150 calls are too few for the breaker to trip, so a second test audits 1 200 dev
calls with 1, 2 and 4 workers and requires identical, non-empty breaker events.

Not compared, by design: `manifest.json` and `timings.json` (time of day, durations, the worker
count) and the layout of the per-shard audit files (which shard file holds a call depends on the
worker count; its chain does not). Writing this test found that `report.json` held the worker
count; it was moved to `timings.json`.

Why it holds: per-call state is owned by one shard (blake2b routing, never `hash()`); outputs are
merged in a fixed order (call id, line number); every set that reaches an output is sorted;
the simulator and the bootstrap use seeded generators keyed by strings, not process state.
Mutation check: writing the audited intent names in set order instead of sorted makes both the
worker-count and the hash-seed tests fail.
