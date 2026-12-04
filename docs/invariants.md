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
Rule violations join this invariant in Phase 2/3.
