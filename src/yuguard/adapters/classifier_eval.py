"""The intent classifier on its own: per-intent precision and recall at the policy threshold, and
calibration, on the turns of a pack's simulated calls (labels from template categories).

This scores the classifier as if it were consulted on every turn. In the guard it is only a
fallback for intents the lexicon left undecided; its effect on violations shows in the rule
metrics. Dev turns share the training phrasing (optimistic); held-out turns are the honest test.
"""

from __future__ import annotations

from typing import Final

import msgspec

from yuguard.adapters.train import TurnExample, scoped_intents, turn_examples
from yuguard.core.policy import Policy
from yuguard.core.scoring import IntentScorer
from yuguard.eval.calibration import Calibration, calibration
from yuguard.eval.metrics import ratios

CALIBRATION_CALLS: Final = 2000  # calls (from the pack's run sample) whose turns are scored


class IntentScore(msgspec.Struct, frozen=True, kw_only=True):
    intent: str
    support: int
    tp: int
    fp: int
    fn: int
    precision: float | None
    recall: float | None
    f1: float | None


class ClassifierEval(msgspec.Struct, frozen=True, kw_only=True):
    pack: str
    calls: int
    turns: int  # labelled turns scored (identical turns counted every time)
    threshold: float
    unit: str
    intents: tuple[IntentScore, ...]
    micro: IntentScore
    calibration: Calibration


def _score(intent: str, tp: int, fp: int, fn: int) -> IntentScore:
    precision, recall, f1 = ratios(tp, fp, fn)
    return IntentScore(
        intent=intent,
        support=tp + fn,
        tp=tp,
        fp=fp,
        fn=fn,
        precision=None if precision is None else round(precision, 6),
        recall=None if recall is None else round(recall, 6),
        f1=None if f1 is None else round(f1, 6),
    )


def score_examples(
    examples: list[TurnExample], policy: Policy, scorer: IntentScorer, pack: str, calls: int
) -> ClassifierEval:
    cfg = policy.classifier
    if cfg is None:
        msg = "the policy has no classifier section"
        raise ValueError(msg)
    counts = {i: [0, 0, 0] for i in cfg.intents}
    probs: list[float] = []
    labels: list[bool] = []
    weights: list[int] = []
    for e in examples:
        predicted = scorer.proba(e.text)
        for intent in scoped_intents(policy, cfg, e.speaker):
            p, truth = predicted[intent], intent in e.intents
            probs.append(p)
            labels.append(truth)
            weights.append(e.count)
            row = counts[intent]
            if p >= cfg.threshold:
                row[0 if truth else 1] += e.count
            elif truth:
                row[2] += e.count
    per_intent = tuple(_score(i, *counts[i]) for i in cfg.intents)
    total = [sum(counts[i][k] for i in cfg.intents) for k in range(3)]
    return ClassifierEval(
        pack=pack,
        calls=calls,
        turns=sum(e.count for e in examples),
        threshold=cfg.threshold,
        unit="(turn, intent) for the speaker's classifier intents",
        intents=per_intent,
        micro=_score("ALL", *total),
        calibration=calibration(probs, labels, weights),
    )


def evaluate_classifier(
    pack: str, policy: Policy, scorer: IntentScorer, seed: int, calls: int
) -> ClassifierEval:
    """Score the classifier on the turns of the first ``calls`` calls of ``pack`` (seed ``seed``)."""
    return score_examples(turn_examples(pack, policy, seed, calls), policy, scorer, pack, calls)
