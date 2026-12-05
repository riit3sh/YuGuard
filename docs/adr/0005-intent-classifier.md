# ADR 0005: TF-IDF character n-grams + logistic regression, as a fallback only

**Status:** accepted (Phase 5)

**Context.** A lexicon misses paraphrases. A transformer would be heavier than the whole guard
(torch is excluded: image size, cold start under 3 minutes, CPU latency per turn).

**Decision.** For intents the lexicon left undecided in a turn, a TF-IDF of character n-grams
(2-5, within word boundaries) and one logistic regression per intent, trained when an audit starts
on simulated dev turns (labels from template categories, never from the lexicon). Fallback only,
and only for intents that raise a finding: an intent that clears an obligation (disclosures,
escalation acknowledgement) is lexicon-only, since a false positive there would hide a violation
(`docs/AI_LOG.md` #28; the parser refuses it). Profiling showed scikit-learn's per-call overhead
was 93% of a 10k-call run, so the fitted model is compiled into `core/scoring.LinearCharScorer`
(pure Python, parity with scikit-learn within 1e-9): scoring 1 746.6 -> 58.2 s.

**Consequences.** Measured, not assumed (`docs/EVAL.md`, `eval-v4-blind2-first-dc731273babc.json`):
on text it never saw, the classifier alone finds 0.1% of blind and 6.0% of blind2 intents (ECE
0.030 / 0.028); on held-out 25.7% (ECE 0.022), on dev, its training source, 97.5%. It is
calibrated but learns the wording of about a hundred template lines, not the concept: a marginal
component that adds almost nothing on unseen text. Generalisation came from broadening the lexicon by concept (v3, v4), each version
scored on a blind pack written after it.
