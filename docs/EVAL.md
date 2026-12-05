# Evaluation protocol

How YuGuard's detection quality is measured, and what keeps the measurement honest.

## Data
Calls come from the simulator (`src/yuguard/sim/`), scripted from a **template pack**. Every
line in a pack sits under a semantic category (a guarantee claim, a missed escalation, a wrong
balance...). A call's label lists the `(rule_id, turn)` pairs the **policy** says must fire for
that script: the oracle reads the policy's hours, tolerances and turn windows, and never the
lexicon. So a phrasing the lexicon does not know becomes a false negative, and a neutral line it
wrongly matches becomes a false positive.

- `dev` pack: the phrasings the v1 lexicon was written against. Used to build and debug.
- `heldout` pack: written **after** the lexicon freeze below, with different phrasing
  (paraphrases, more Romanized Hinglish, other amount renderings). It was the headline test for
  v1 and v2. Its misses were then read while writing policy v3, so it is **not** out-of-sample
  for v3.
- `blind` pack: written by a separate agent that never saw any policy file, and committed after
  policy v3 (docs/BLIND_PACK.md has the prompt and the limits). It is the headline test for v3,
  and `make run` scores it first.

## Metrics
Unit: a violation `(call_id, rule_id, turn)`; `turn` is null for call-level rules (R01). Exact
match = true positive. Per rule: precision, recall, F1; plus the micro total. 95% intervals come
from a call-level (cluster) percentile bootstrap, 1000 replicates, fixed seed. Errors are
grouped by template category in `eval.json` and the report.

## Lexicon freeze
The rule lexicon (intent phrases, co-occurrence anchors and targets, negators, R03 balance cues)
lives in `policies/v1.yaml`. It is frozen as of this commit:

| | |
|---|---|
| file | `policies/v1.yaml` |
| sha256 | `8fab8c2a3c687cfe6ed4139098d7261f962df1bf015f13d2798c103b027990d2` |
| last changed in | `44f1df0` (Phase 3, added `stream.max_pending_frames`; the lexicon itself dates from Phase 2) |
| frozen at | `4423044` (code state when the freeze was recorded) |
| intents / phrases | 10 intents, 144 phrases |

The held-out pack did not exist when this was recorded. Any later change to the lexicon is
logged in `docs/AI_LOG.md`, and both the first and the latest held-out scores are reported.

## Known limits of this protocol
- The same author (an AI assistant, see `docs/AI_LOG.md`) wrote the lexicon, the dev pack and the
  held-out pack. The held-out pack is different phrasing by design, not an independent sample of
  real calls; it measures robustness to paraphrase, not field accuracy. The blind pack's author
  never saw the lexicon, but it is the same model family and was given the same category
  definitions, so it tests phrasing, not new kinds of violation.
- Synthetic calls are clean text: no ASR errors, no crosstalk, English and Romanized Hinglish only.
- Labels cover the seven must-tier rules; the oracle supports `within_agent_turns = 1` and
  `max_agent_turns = 1` (the policy's values) and one escalation trigger per call.

## First held-out score (lexicon only, before any classifier)
`docs/bench/eval-heldout-first-e0fe3c92ebd9.json` (20 000 held-out + 5 000 dev calls, seed 20261206,
code `e0fe3c9`, policy sha256 `8fab8c2a...`). Dev scores every rule at 100%; held-out does not.
Read from that file's `misses_by_category` / `false_alarms_by_category`:

- R02: 4 of the 5 held-out disclosure phrasings are not recognised, so calls that did disclose are
  flagged (precision collapses). R08/R09: most paraphrased triggers ("don't ever ring this number
  again", "i got laid off") are not recognised, so missed escalations go unflagged and R09, which
  depends on the trigger, is missed too; unrecognised acknowledgements cause R08 false alarms.
- R04: 3 of 7 claim phrasings missed ("returns are fully locked in", "zero chance of losing").
- R03: every miss is "at the least you'd need to pay {amount}", which has no balance cue.
- R11: every miss is "please read back the code, it's {otp}": a short secret with no cue word is
  not redacted, so **that code stays in clear text in the audit log**. This is outside I1's stated
  scope (secrets after a cue word) but it is a real privacy gap; the fix is a post-freeze policy
  change, logged in AI_LOG and re-scored (Phase 5).

This is the expected failure mode of a pure lexicon on paraphrase, and the reason for the
dev-trained classifier fallback in Phase 5. The lexicon was not changed after this score.

## Changes after the freeze, and every held-out score since
Policy changes made after the first held-out score go into `policies/v2.yaml`; `v1.yaml` stays as
frozen (`tests/unit/test_policy.py` pins its sha256 and checks that v2 differs from it only where
v2's header says). Scores in order, each from a committed file (20 000 held-out calls, seed 20261206):

| # | Change | Code | Policy | File | Held-out micro F1 [95% CI] |
|---|---|---|---|---|---|
| 1 | first score, lexicon only | `e0fe3c9` | v1 | `eval-heldout-first-e0fe3c92ebd9.json` | 34.7% [34.0, 35.5] |
| 2 | secret cue word "code" (AI_LOG #24) | `5077923` | v2 | `eval-heldout-v2-lexicon-5077923646ff.json` | 35.2% [34.5, 36.0] |

Change 2 moved R11 only: recall 89.3% -> 100% (78 misses -> 0, so no short code stays in clear text
in the held-out audit log); every other rule's counts are identical and dev stays at 100%.

Score 2 is also the first run with the circuit breaker (v2). The breaker counts what the guard
*flags*, so on held-out phrasing R02's 14 642 false alarms make 82% of the healthy version's calls
look violating: it trips `v13` 57 times and would refuse 10 682 of its calls. On dev, `v13` never
trips and `v14` trips 6 times. A detector that does not recognise new phrasing stops the version
(the safe direction); the remedy belongs to the detector.
