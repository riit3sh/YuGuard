"""Intent tagging on shielded turns (lexicon now; a classifier fallback plugs in at Phase 5).

Intents, their phrases, speaker scope and negation handling all come from the policy. The tagger
is stateless: the same shielded turn always gives the same intents.
"""

from __future__ import annotations

from typing import Final

import msgspec

from yuguard.core.lexicon import PhraseMatcher, TokenView, is_negated
from yuguard.core.policy import Policy
from yuguard.core.redaction import RedactedText
from yuguard.core.types import Detector, EntityTag, Quantity, ShieldedTurn, Speaker

LEXICON_CONFIDENCE: Final = 1.0


class IntentHit(msgspec.Struct, frozen=True):
    intent: str
    start: int  # character span in the turn's redacted text
    end: int
    detector: Detector
    confidence: float


class TaggedTurn(msgspec.Struct, frozen=True):
    """A completed, shielded turn with its token view and intents."""

    speaker: Speaker
    turn: int
    text: RedactedText
    entities: tuple[EntityTag, ...]
    quantities: tuple[Quantity, ...]
    view: TokenView
    intents: tuple[IntentHit, ...]

    def first(self, names: frozenset[str] | tuple[str, ...]) -> IntentHit | None:
        return next((h for h in self.intents if h.intent in names), None)

    @property
    def intent_names(self) -> frozenset[str]:
        return frozenset(h.intent for h in self.intents)


class IntentTagger:
    def __init__(self, policy: Policy) -> None:
        self._neg = policy.negation
        self._matchers: dict[Speaker, PhraseMatcher] = {s: PhraseMatcher() for s in Speaker}
        self._negatable = {name: spec.negatable for name, spec in policy.intents.items()}
        for name, spec in sorted(policy.intents.items()):
            for speaker in Speaker:
                if spec.speaker in ("any", speaker.value):
                    self._matchers[speaker].add_phrases(name, spec.phrases)
                    self._matchers[speaker].add_cooccur(name, spec.cooccur)

    def tag(self, shielded: ShieldedTurn, speaker: Speaker, turn: int) -> TaggedTurn:
        view = TokenView.of(shielded.text)
        hits: list[IntentHit] = []
        for m in self._matchers[speaker].find(view):
            if self._negatable[m.label] and is_negated(view, m, self._neg):
                continue
            start, end = view.char_span(m.first, m.last)
            hits.append(IntentHit(m.label, start, end, Detector.LEXICON, LEXICON_CONFIDENCE))
        return TaggedTurn(
            speaker=speaker,
            turn=turn,
            text=shielded.text,
            entities=shielded.entities,
            quantities=shielded.quantities,
            view=view,
            intents=tuple(hits),
        )
