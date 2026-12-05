"""Calibration of predicted probabilities: reliability bins, expected calibration error, Brier score.

ECE = sum over equal-width probability bins of (bin weight / total weight) x |fraction of
positives in the bin - mean predicted probability in the bin|. A calibrated model's "0.8" is
right about 80% of the time; ECE is the weighted average gap. Weights are counts (identical
examples merged), so every example counts once per occurrence.
"""

from __future__ import annotations

from collections.abc import Sequence

import msgspec


class ReliabilityBin(msgspec.Struct, frozen=True, kw_only=True):
    low: float
    high: float
    count: int
    mean_probability: float | None
    positive_rate: float | None


class Calibration(msgspec.Struct, frozen=True, kw_only=True):
    count: int  # weighted number of (example, class) pairs
    positives: int
    ece: float | None  # None when there is nothing to score
    brier: float | None
    bins: tuple[ReliabilityBin, ...]


def calibration(
    probs: Sequence[float], labels: Sequence[bool], weights: Sequence[int], n_bins: int = 10
) -> Calibration:
    if not len(probs) == len(labels) == len(weights):
        msg = "probs, labels and weights must have the same length"
        raise ValueError(msg)
    if n_bins < 1:
        msg = "n_bins must be >= 1"
        raise ValueError(msg)
    count = [0] * n_bins
    sum_p = [0.0] * n_bins
    pos = [0] * n_bins
    brier = 0.0
    for p, y, w in zip(probs, labels, weights, strict=True):
        if not 0.0 <= p <= 1.0:
            msg = f"probability out of [0, 1]: {p}"
            raise ValueError(msg)
        b = min(int(p * n_bins), n_bins - 1)
        count[b] += w
        sum_p[b] += w * p
        pos[b] += w * y
        brier += w * (p - y) ** 2
    total = sum(count)
    bins = tuple(
        ReliabilityBin(
            low=round(b / n_bins, 6),
            high=round((b + 1) / n_bins, 6),
            count=count[b],
            mean_probability=round(sum_p[b] / count[b], 6) if count[b] else None,
            positive_rate=round(pos[b] / count[b], 6) if count[b] else None,
        )
        for b in range(n_bins)
    )
    if not total:
        return Calibration(count=0, positives=0, ece=None, brier=None, bins=bins)
    gaps = (abs(pos[b] - sum_p[b]) for b in range(n_bins) if count[b])  # count x |rate - mean p|
    ece = sum(gaps) / total
    return Calibration(
        count=total, positives=sum(pos), ece=round(ece, 6), brier=round(brier / total, 6), bins=bins
    )
