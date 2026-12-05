"""The intent classifier as the core sees it: an interface, no implementation.

Core never imports scikit-learn. An adapter trains a model and injects a scorer into the
pipeline; the core only asks for probabilities of shielded turn text, so the classifier never
sees raw text and core stays pure and deterministic.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from yuguard.core.redaction import RedactedText


class IntentScorer(Protocol):
    def proba(self, text: RedactedText) -> Mapping[str, float]:
        """Probability, for one shielded turn, of each intent the scorer was trained on."""
        ...
