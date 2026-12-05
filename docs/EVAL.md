# Evaluation protocol

How YuGuard's detection quality is measured, and what keeps the measurement honest.

## Data
Calls come from the simulator (`src/yuguard/sim/`), scripted from a **template pack**. Every
line in a pack sits under a semantic category (a guarantee claim, a missed escalation, a wrong
balance...). A call's label lists the `(rule_id, turn)` pairs the **policy** says must fire for
that script: the oracle reads the policy's hours, tolerances and turn windows, and never the
lexicon. So a phrasing the lexicon does not know becomes a false negative, and a neutral line it
wrongly matches becomes a false positive.

- `dev` pack (**development set**): the phrasings the v1 lexicon was written against. Used to
  build and debug.
- `heldout` pack (**development set** since score 1): written **after** the lexicon freeze below,
  with different phrasing (paraphrases, more Romanized Hinglish, other amount renderings). Its
  first score (score 1, v1) is out-of-sample; its misses were then read to write v2's one change
  and policies v3 and v4, so every later held-out score is development data, not evidence.
- `blind` pack: written by a separate agent that never saw any policy file, and committed after
  policy v3 (docs/BLIND_PACK.md has the prompt and the limits): the test for v3. v4 was written
  after blind's per-rule score had been read, so blind is not out-of-sample for v4.
- `blind2` pack: written the same way by another agent and committed after policy v4: the test
  for v4, and for v3 too (it postdates both). `make run` scores it first.

## Scores: every committed run
One table for every score in `docs/bench/eval-*.json`. 20 000 calls per pack (dev 5 000), seed
20261206; micro over the seven must-tier rules; call-level bootstrap 95% CI (see Metrics).
**Out-of-sample rows come first: they are the evidence.** Dev and held-out rows are development
sets: the lexicon was written or corrected against their lines, so their scores show only that it
matches what it was built from. Scores 1 and 2 are lexicon only; from score 3 on, lexicon plus the
dev-trained classifier fallback.

| Score # | Policy | Pack | Out-of-sample for this policy? | Micro F1 [95% CI] | Precision | Recall |
|---|---|---|---|---|---|---|
| 5 | v4 (default) | blind2 | **yes** | **38.6% [37.7, 39.4]** | 26.8% | 68.5% |
| 6 | v3 | blind2 | **yes** | 36.8% [35.9, 37.6] | 25.7% | 64.6% |
| 4 | v3 | blind | **yes** | 55.3% [54.3, 56.3] | 49.3% | 63.1% |
| 1 | v1 | held-out | **yes** (first held-out score only) | 34.7% [34.0, 35.5] | 22.9% | 71.9% |
| 5 | v4 | blind | no: v4 written after blind's score was read | 61.7% [60.7, 62.6] | 53.7% | 72.4% |
| 2 | v2, lexicon only | held-out | no: development set (v2's change came from its misses) | 35.2% [34.5, 36.0] | 23.2% | 73.2% |
| 3 | v2 + classifier | held-out | no: development set | 35.3% [34.6, 36.1] | 23.3% | 73.5% |
| 4 | v3 | held-out | no: development set | 54.1% [53.3, 55.1] | 41.1% | 79.1% |
| 5 | v4 | held-out | no: development set (every line checked by a test) | 100% [100, 100] | 100% | 100% |
| 1-5 | v1, v2, v3, v4 | dev | no: development set | 100% [100, 100] in every file | 100% | 100% |

Files (code commit): score 1 `eval-heldout-first-e0fe3c92ebd9.json` (`e0fe3c9`); 2
`eval-heldout-v2-lexicon-5077923646ff.json` (`5077923`); 3
`eval-heldout-v2-classifier-af4c4cfd32e4.json` (`af4c4cf`); 4 `eval-v3-blind-first-58870cb71ad8.json`
(`58870cb`); 5 `eval-v4-blind2-first-dc731273babc.json` (`dc73127`); 6
`eval-v3-on-blind2-9a094d3d642d.json` (`9a094d3`, the same blind2 calls as score 5). Each file
also holds per-rule scores, misses and false alarms by template category, and the breaker events.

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

## Score 1: first held-out score (lexicon only, out-of-sample for v1)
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

## Changes after the freeze (scores 2 and 3, held-out as a development set)
Policy changes made after the first held-out score go into `policies/v2.yaml`; `v1.yaml` stays as
frozen (`tests/unit/test_policy.py` pins its sha256 and checks that v2 differs from it only where
v2's header says). Score 2 adds the secret cue word "code" (AI_LOG #24); score 3 adds the intent
classifier fallback (Phase 5). Both are in the table above.

Change 2 moved R11 only: recall 89.3% -> 100% (78 misses -> 0, so no short code stays in clear text
in the held-out audit log); every other rule's counts are identical and dev stays at 100%.

Score 2 is also the first run with the circuit breaker (v2). The breaker counts what the guard
*flags*, so on held-out phrasing R02's 14 642 false alarms make 82% of the healthy version's calls
look violating: it trips `v13` 57 times and would refuse 10 682 of its calls. On dev, `v13` never
trips and `v14` trips 6 times. A detector that does not recognise new phrasing stops the version
(the safe direction), but it also stops a healthy one: see "Limitations" in the README.

Score 3: only R09 moved (recall 3.4% -> 6.5%). The classifier on its own (turns of 2 000 calls,
its seven intents) has held-out precision 100%, recall 25.7%, ECE 0.022 (dev: recall 97.5%, ECE
0.007): it is calibrated, but it learned the wording of the dev lines, not the concepts.

## Policy v3 and v4, each scored on a blind pack written after it (scores 4 to 6)
Held-out's misses were then read to write policy v3 (concept-broadened lexicon, change 4), so
held-out stopped being a test for v3 and became a development set. Each later policy is scored on
a pack written by a separate agent that never saw any policy file, committed after the policy
(`docs/BLIND_PACK.md`). Micro scores are in the table above; per-rule figures below come from
the same files.

Score 4, blind, per rule: R01 and R11 near 100% (R11 recall 93.2%: one-time codes read out with
no cue word); R02 precision 36.3% (one disclosure phrasing not recognised: 2 678 false alarms);
R03 recall 14.6% (balance phrasings without a v3 cue word); R04 recall 32.5%; R08 precision 18.6%
(unrecognised acknowledgements); R09 recall 11.6%. The classifier alone found 0.1% of blind
intents. On held-out, v3 fixed R02 (precision 9.8% -> 100%) but read the question "will there be
extra charges" as a dispute: R08 false alarms 72 -> 5 769 (AI_LOG #30).

Policy v4 (change 5) checks the lexicon against every dev and held-out line
(`tests/unit/test_lexicon_packs.py`), removes v3's three false matches, adds a concept for each
held-out miss, and broadens R03 cues and secret cue words. It was written after score 4 had been
read per rule and category (not per line), so blind is not out-of-sample for v4: blind2 is.

Score 5, blind2, per rule: R01 and R11 100%; R02 precision 13.0% (four of the seven combined
disclosure openings not recognised: 10 602 false alarms, the fail-closed direction); R03 recall
63.4%; R04 recall 8.9% (claim phrasings without a v4 concept); R08 F1 36.4% (unrecognised
acknowledgements); R09 recall 12.4%. The classifier alone found 6.0% of blind2 intents (ECE
0.028). The same file also scores v4 on blind (table), which is not out-of-sample for v4. No
policy was changed after score 5.

### Fair comparison: v3 and v4 on the same blind2 calls (score 6)
blind2 was written after v4, so it is out-of-sample for both policies. Score 6 runs v3 on the
same 20 000 blind2 calls (seed 20261206) with `make eval POLICY=policies/v3.yaml`. v4 scores
higher on micro F1, and the two intervals do not overlap (table). R11 recall, the share of
identifiers and one-time codes the agent read out that were caught and redacted, is 100% (741 of
741) under both policies.

Only two rules differ: R03 recall 63.4% (v4) vs 40.6% (v3) and R09 recall 12.4% vs 6.4%; the
counts for R01, R02, R04, R08 and R11 are identical. Neither policy leaves a one-time code in
clear text on blind2. Decision rule, fixed before this run: switch the default to v3 only if v3
beats v4 on blind2 micro F1 with non-overlapping intervals **and** leaves no code in clear text.
v3 scores lower, so **v4 stays the default** (docs/AI_LOG.md, "Decisions").

What the two blind scores say: a concept lexicon checked against every known line is exact on
the phrasings it was built from (dev and held-out: 100%) and finds 63-69% of violations on text
written by someone who never saw it, with many false alarms where an unseen phrasing should clear
an obligation (a disclosure, an acknowledgement). Those false alarms err towards a flag. Closing
the gap needs a model of meaning trained on far more varied text than about a hundred template
lines per pack; the char n-gram classifier, trained on dev only, does not supply it.

Pack sizes (phrasing lines): dev 103, held-out 104, blind 171, blind2 171.
