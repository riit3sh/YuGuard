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
- short secrets (3+ digits) within `secret_cue_window` words after a cue (OTP, PIN, CVV, password);
- renderings: plain, grouped with any of ` - . , /`, digit-by-digit speech, "double/triple",
  "oh" for zero, pair speech ("forty one eleven"), mixed digits and words, full-width and
  Devanagari digits, zero-width and no-break characters inside numbers.

Guarantee mechanism: redaction is fail-closed. Any chain of number groups with
>= `min_id_digits` digits is redacted; checksums only choose the label.

Not in scope: PII interrupted by unrelated words ("4111 umm 1111 ..."), emails spoken as
"john dot doe at gmail", numbers in non-English number words other than lakh/crore/hazaar,
names and addresses.

**End-to-end half (Phase 4):** every byte of every CLI output is scanned.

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
policy. Mutation check: an off-by-one in R08 makes this test fail.
