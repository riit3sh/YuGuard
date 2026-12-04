"""Call-level (cluster) bootstrap for precision, recall and F1.

Violations within one call are correlated (one script, one agent version), so the resampling
unit is the call: each replicate draws ``n`` calls with replacement and sums their tp/fp/fn
counts. The 95% interval is the 2.5th-97.5th percentile of the replicate metric (percentile
bootstrap). Replicates where a metric is undefined (no predictions, no labels) are skipped for
that metric. A fixed seed makes the intervals reproducible.
"""

from __future__ import annotations

import msgspec
import numpy as np
import numpy.typing as npt

from yuguard.eval.metrics import FN, FP, TP


class Interval(msgspec.Struct, frozen=True, array_like=True):
    low: float
    high: float


class RuleIntervals(msgspec.Struct, frozen=True, kw_only=True):
    precision: Interval | None
    recall: Interval | None
    f1: Interval | None


def _percentiles(values: npt.NDArray[np.float64]) -> Interval | None:
    finite = values[~np.isnan(values)]
    if finite.size == 0:
        return None
    lo, hi = np.percentile(finite, [2.5, 97.5])
    return Interval(round(float(lo), 6), round(float(hi), 6))


def _metrics(sums: npt.NDArray[np.int64]) -> tuple[npt.NDArray[np.float64], ...]:
    """sums: replicates x groups x 3 -> precision, recall, f1 (replicates x groups), NaN if undefined."""
    tp = sums[..., TP].astype(np.float64)
    fp = sums[..., FP].astype(np.float64)
    fn = sums[..., FN].astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        precision = np.where(tp + fp > 0, tp / (tp + fp), np.nan)
        recall = np.where(tp + fn > 0, tp / (tp + fn), np.nan)
        denom = precision + recall
        f1 = np.where(denom > 0, 2 * precision * recall / denom, 0.0)
        f1 = np.where(np.isnan(precision) | np.isnan(recall), np.nan, f1)
    return precision, recall, f1


def bootstrap(counts: npt.NDArray[np.int64], replicates: int, seed: int) -> list[RuleIntervals]:
    """``counts``: calls x groups x 3. Returns one interval set per group (rule, or the micro total)."""
    n_calls, n_groups, _ = counts.shape
    if n_calls == 0 or replicates < 1:
        return [RuleIntervals(precision=None, recall=None, f1=None) for _ in range(n_groups)]
    rng = np.random.default_rng(seed)
    flat = counts.reshape(n_calls, n_groups * 3)
    sums = np.empty((replicates, n_groups * 3), dtype=np.int64)
    for b in range(replicates):
        weights = np.bincount(rng.integers(0, n_calls, n_calls), minlength=n_calls)
        sums[b] = weights @ flat
    precision, recall, f1 = _metrics(sums.reshape(replicates, n_groups, 3))
    return [
        RuleIntervals(
            precision=_percentiles(precision[:, g]),
            recall=_percentiles(recall[:, g]),
            f1=_percentiles(f1[:, g]),
        )
        for g in range(n_groups)
    ]
