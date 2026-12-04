# AI Assistance Log

Feeds SUBMISSION.md section 8. Every real mistake goes here: symptom, diagnosis, fix, commit.
No invented entries.

## Tools and models used
| Tool | Model | Used for |
|---|---|---|
| Claude Code (VS Code extension) | Claude Opus 5.5 | planning, implementation, tests, docs |

## Mistakes found and fixed
| # | Phase | Symptom | Diagnosis | Fix | Commit |
|---|---|---|---|---|---|
| 1 | 0 | Planned to make `RedactedText` a `str` subclass stored in msgspec Structs | A spike showed `msgspec.json.encode` raises `TypeError: Encoding objects of type ... is unsupported` for `str` subclasses; the plan assumed it would work | Kept the sealed `str` subclass (mypy still rejects plain `str`); adapters will encode with an `enc_hook` | Phase 1 feat commit |
| 2 | 1 | I7 Hypothesis test failed on the input `'and '`: streamed emissions joined to `''`, final text was `'and'` | `close()` returned the whole turn but not the last emission, so text held back at end of turn never reached a streaming consumer (a live monitor would silently lose turn tails) | Added `TurnShield.finish() -> (tail, turn)`; `close()` delegates to it. Test assertion unchanged | Phase 1 feat commit |
| 3 | 1 | I1 Hypothesis test leaked an OTP: `"otp is 10.1"` kept `101` | The secret-cue check ran only for plain digit runs; a decimal-looking OTP took the amount branch first | Cue check moved before the amount branch: after a cue, any number with >= `min_secret_digits` digits is redacted (fail-closed) | Phase 1 feat commit |
| 4 | 1 | `"oh oh oh"` (000) was not read as zeros | "oh" counted as zero only next to a unit/digit word, not next to another "oh" | `ZERO_LIKE` added to the numeric-neighbour set; covered by a table test | Phase 1 feat commit |
| 5 | 1 | ruff PLE2515 flagged invisible characters in `normalizer.py` and tests | Unicode escapes (`\u200b`, `\u00a0`) in my tool-call text were decoded before reaching the shell, so files got literal invisible characters instead of escape sequences (it happened twice, the second time in this log) | Regenerated the escapes with the backslash built from `chr(92)`; scanned all files for invisible characters; rule for later phases: write escapes via `chr(92)` or the Edit tool, then check bytes with `od -c` | Phase 1 feat commit |
| 6 | 2 | Loading `policies/v1.yaml` failed: `Expected str, got bool - at $.negation.before[1]` | YAML 1.1 reads a bare `no` as boolean `false` (the "Norway problem"). I wrote the negator list without quoting it; the typed schema caught it instead of silently dropping the most common negator | Quoted `"no"`; added a regression test that the unquoted form is refused | Phase 2 feat commit |
| 7 | 2 | Unit test `test_unknown_key_is_an_error` failed: a typo `shield.min_id_digit` was accepted | `ShieldConfig` (written in Phase 1) lacked `forbid_unknown_fields=True`, unlike the Phase 2 policy structs, so a misspelt threshold would be silently ignored | Added `forbid_unknown_fields=True` to `ShieldConfig`; test unchanged | Phase 2 feat commit |
| 8 | 2 | Design review before the tests: negation "inside the match" would have negated the phrases "will not call you again" and "do not call list" by their own words | In-span negation is only right for anchor/target co-occurrences ("returns are not guaranteed"), not for fixed phrases that contain a negator | `Match.cooccur` flag; in-span negation only for co-occurrences; table tests cover both | Phase 2 feat commit |
