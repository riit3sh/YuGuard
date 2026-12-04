"""Per-rule detection metrics.

Unit of evaluation: a violation is ``(call_id, rule_id, turn)``, where ``turn`` is the turn the
rule fired on (None for call-level rules such as R01). A predicted unit that matches a label
exactly is a true positive; an unmatched prediction is a false positive; an unmatched label is a
false negative. Every rule fires at most once per turn, so these are sets.

The per-call count matrix (calls x rules x {tp, fp, fn}) is kept, because the bootstrap
resamples calls, not violations (violations in one call are not independent).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

import msgspec
import numpy as np
import numpy.typing as npt

TP: Final = 0
FP: Final = 1
FN: Final = 2

Unit = tuple[str, int | None]  # (rule_id, turn) within one call


class RuleScore(msgspec.Struct, frozen=True, kw_only=True):
    rule_id: str
    support: int  # labelled violations
    predicted: int
    tp: int
    fp: int
    fn: int
    precision: float | None  # None when nothing was predicted
    recall: float | None  # None when nothing was labelled
    f1: float | None


def ratios(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    if precision is None or recall is None:
        f1 = None
    else:
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def score(rule_id: str, tp: int, fp: int, fn: int) -> RuleScore:
    precision, recall, f1 = ratios(tp, fp, fn)
    return RuleScore(
        rule_id=rule_id,
        support=tp + fn,
        predicted=tp + fp,
        tp=tp,
        fp=fp,
        fn=fn,
        precision=precision,
        recall=recall,
        f1=f1,
    )


class Confusion:
    """Matches predictions to labels, call by call, and keeps the per-call counts."""

    def __init__(self, rules: Sequence[str]) -> None:
        self.rules = tuple(rules)
        self._index = {r: i for i, r in enumerate(self.rules)}
        self.call_ids: list[str] = []
        self._rows: list[npt.NDArray[np.int64]] = []
        self.misses: list[tuple[str, str, int | None]] = []  # (call_id, rule, turn) false negatives
        self.false_alarms: list[tuple[str, str, int | None]] = []

    def add_call(self, call_id: str, expected: Iterable[Unit], predicted: Iterable[Unit]) -> None:
        exp = {u for u in expected if u[0] in self._index}
        pred = {u for u in predicted if u[0] in self._index}
        row = np.zeros((len(self.rules), 3), dtype=np.int64)
        for rule, _turn in exp & pred:
            row[self._index[rule], TP] += 1
        for rule, turn in sorted(pred - exp, key=_unit_key):
            row[self._index[rule], FP] += 1
            self.false_alarms.append((call_id, rule, turn))
        for rule, turn in sorted(exp - pred, key=_unit_key):
            row[self._index[rule], FN] += 1
            self.misses.append((call_id, rule, turn))
        self.call_ids.append(call_id)
        self._rows.append(row)

    def counts(self) -> npt.NDArray[np.int64]:
        """calls x rules x 3 array of tp/fp/fn."""
        if not self._rows:
            return np.zeros((0, len(self.rules), 3), dtype=np.int64)
        return np.stack(self._rows)

    def scores(self) -> list[RuleScore]:
        totals = self.counts().sum(axis=0)
        return [score(r, int(t[TP]), int(t[FP]), int(t[FN])) for r, t in zip(self.rules, totals, strict=True)]

    def micro(self) -> RuleScore:
        t = self.counts().sum(axis=(0, 1))
        return score("ALL", int(t[TP]), int(t[FP]), int(t[FN]))


def _unit_key(unit: Unit) -> tuple[str, int]:
    return unit[0], -1 if unit[1] is None else unit[1]


def by_category(
    errors: Iterable[tuple[str, str, int | None]], notes: Mapping[str, Mapping[int, str]]
) -> dict[str, dict[str, int]]:
    """rule -> template categories of the turns where errors happened -> count (error analysis)."""
    out: dict[str, dict[str, int]] = {}
    for call_id, rule, turn in errors:
        cat = "call" if turn is None else notes.get(call_id, {}).get(turn, "?")
        bucket = out.setdefault(rule, {})
        bucket[cat] = bucket.get(cat, 0) + 1
    return {r: dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))) for r, c in sorted(out.items())}
