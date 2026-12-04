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
  (paraphrases, more Romanized Hinglish, other amount renderings). Headline numbers are held-out.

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
  real calls; it measures robustness to paraphrase, not field accuracy.
- Synthetic calls are clean text: no ASR errors, no crosstalk, English and Romanized Hinglish only.
- Labels cover the seven must-tier rules; the oracle supports `within_agent_turns = 1` and
  `max_agent_turns = 1` (the policy's values) and one escalation trigger per call.
