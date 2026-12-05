"""The intent classifier as the core sees it, and a pure scorer for the linear model behind it.

Core never imports scikit-learn. An adapter trains a model and injects a scorer into the
pipeline; the core only asks for probabilities of shielded turn text, so the classifier never
sees raw text and core stays pure and deterministic.

``LinearCharScorer`` computes the trained model's probabilities from its exported weights:
TF-IDF of character n-grams within word boundaries (scikit-learn's ``char_wb`` analyzer:
lowercase, split on whitespace, pad each word with a space on both sides), sublinear tf
(1 + log count), idf weights, L2 normalisation, then one logistic regression per intent. It is
the same arithmetic as scikit-learn without the per-call input validation that dominated the
classifier's cost (docs/PERF.md); tests/unit/test_scorer_parity.py holds it to within 1e-9 of
scikit-learn's own probabilities.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping
from typing import Protocol

import numpy as np
import numpy.typing as npt

from yuguard.core.redaction import RedactedText


class IntentScorer(Protocol):
    def proba(self, text: RedactedText) -> Mapping[str, float]:
        """Probability, for one shielded turn, of each intent the scorer was trained on."""
        ...


def char_wb_ngrams(text: str, ngram_min: int, ngram_max: int) -> list[str]:
    """scikit-learn's ``char_wb`` n-grams of ``text``, lowercased: same n-grams, same counts."""
    grams: list[str] = []
    for word in text.lower().split():
        padded = f" {word} "
        size = len(padded)
        for n in range(ngram_min, ngram_max + 1):
            if size <= n:  # the padded word fits in one n-gram: counted once, longer n add nothing
                grams.append(padded)
                break
            grams.extend([padded[i : i + n] for i in range(size - n + 1)])
    return grams


def _sigmoid(z: float) -> float:
    if z >= 0.0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


class LinearCharScorer:
    """``IntentScorer`` for TF-IDF (``char_wb``, sublinear tf, l2) + one logistic regression per intent."""

    def __init__(
        self,
        *,
        intents: tuple[str, ...],
        ngram_min: int,
        ngram_max: int,
        vocabulary: Mapping[str, int],
        idf: npt.ArrayLike,
        coef: npt.ArrayLike,
        intercepts: npt.ArrayLike,
    ) -> None:
        idf_a = np.asarray(idf, dtype=np.float64)
        coef_a = np.asarray(coef, dtype=np.float64)
        intercepts_a = np.asarray(intercepts, dtype=np.float64)
        n_features = len(vocabulary)
        problems = []
        if not 1 <= ngram_min <= ngram_max:
            problems.append("need 1 <= ngram_min <= ngram_max")
        if idf_a.shape != (n_features,):
            problems.append(f"idf shape {idf_a.shape}, expected ({n_features},)")
        if coef_a.shape != (len(intents), n_features):
            problems.append(f"coef shape {coef_a.shape}, expected ({len(intents)}, {n_features})")
        if intercepts_a.shape != (len(intents),):
            problems.append(f"intercepts shape {intercepts_a.shape}, expected ({len(intents)},)")
        if sorted(vocabulary.values()) != list(range(n_features)):
            problems.append("vocabulary columns must be 0 .. n-1")
        if problems:
            raise ValueError("LinearCharScorer: " + "; ".join(problems))
        self.intents = intents
        self.ngram_min = ngram_min
        self.ngram_max = ngram_max
        self._vocabulary = dict(vocabulary)
        self._idf = idf_a
        self._coef_t: npt.NDArray[np.float64] = np.ascontiguousarray(coef_a.T)  # features x intents
        self._intercepts = [float(b) for b in intercepts_a]

    def decision(self, text: str) -> list[float]:
        """Each intent's logistic-regression score (log-odds) for ``text``."""
        vocabulary = self._vocabulary
        counts = Counter(
            col
            for gram in char_wb_ngrams(text, self.ngram_min, self.ngram_max)
            if (col := vocabulary.get(gram)) is not None
        )
        if not counts:  # no known n-gram: an all-zero row, so only the intercepts remain
            return list(self._intercepts)
        cols = np.fromiter(counts.keys(), dtype=np.intp, count=len(counts))
        tf = np.log(np.fromiter(counts.values(), dtype=np.float64, count=len(counts))) + 1.0
        weights = tf * self._idf[cols]
        x = weights / math.sqrt(float(weights @ weights))
        scores = x @ self._coef_t[cols]
        return [float(s) + b for s, b in zip(scores, self._intercepts, strict=True)]

    def proba(self, text: RedactedText) -> dict[str, float]:
        return {intent: _sigmoid(z) for intent, z in zip(self.intents, self.decision(str(text)), strict=True)}
